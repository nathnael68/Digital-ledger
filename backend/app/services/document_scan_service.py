import difflib
import math
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException, UploadFile, status
from PIL import Image
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.app.core.config import settings
from backend.app.core.logging import logger
from backend.app.models.customer import Customer
from backend.app.models.product import Product
from backend.app.models.sale import Sale
from backend.app.models.sale_item import SaleItem
from backend.app.models.scanned_document import (
    DocumentScanSetting,
    ScannedDocument,
    ScannedDocumentPage,
)
from backend.app.models.user import User
from backend.app.schemas.customer import CustomerCreate
from backend.app.schemas.document_scan import (
    BoundingBox,
    CustomerMatchSuggestion,
    DocumentConfirmInput,
    DocumentExtractionState,
    DocumentReviewUpdateInput,
    DocumentScanSettingsResponse,
    DocumentScanSettingsUpdate,
    DocumentValidationSummary,
    DuplicateSaleCandidate,
    OCRTextRegion,
    PageTransformInput,
    ProductMatchSuggestion,
    ScannedDocumentDetailResponse,
    ScannedDocumentListResponse,
    ScannedDocumentPageResponse,
    ScannedDocumentSummaryResponse,
    ValidationDiscrepancy,
)
from backend.app.schemas.sale import SaleCreate, SaleDetailResponse, SaleItemCreate, SalePaymentInput
from backend.app.services.audit_service import log_audit
from backend.app.services.customer_service import create_customer
from backend.app.services.document_parser import parse_monetary_string, parse_ocr_pages_to_extraction
from backend.app.services.document_storage import (
    delete_stored_file_quietly,
    ensure_file_cached,
    ingest_uploaded_file,
    resolve_storage_path,
    transform_page_preview,
)
from backend.app.services.ocr_provider import (
    OCRPageResult,
    OCRProcessingError,
    OCRRegion,
    extract_embedded_pdf_regions,
    get_ocr_provider,
)
from backend.app.services.sales_service import create_sale, get_sale_by_id


def round_currency(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _safe_decimal(val: Optional[object]) -> Optional[Decimal]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    dec, unread = parse_monetary_string(s)
    if unread or dec is None:
        try:
            return Decimal(s)
        except InvalidOperation:
            return None
    return dec


def _normalize_alnum(s: Optional[str]) -> str:
    if not s:
        return ""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _normalize_phone_tail(phone: Optional[str]) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    return digits[-9:] if len(digits) >= 9 else digits


def get_or_create_scan_settings(db: Session) -> DocumentScanSetting:
    cfg = db.scalar(select(DocumentScanSetting).where(DocumentScanSetting.id == 1))
    if not cfg:
        cfg = DocumentScanSetting(
            id=1,
            max_file_size_mb=settings.OCR_MAX_FILE_SIZE_MB,
            max_pages_per_document=settings.OCR_MAX_PAGES,
            high_confidence_threshold=Decimal("0.85"),
            low_confidence_threshold=Decimal("0.60"),
            unfinalized_retention_days=30,
            active_ocr_provider=settings.OCR_PROVIDER or "rapidocr",
        )
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg


def get_scan_settings_response(db: Session) -> DocumentScanSettingsResponse:
    cfg = get_or_create_scan_settings(db)
    return DocumentScanSettingsResponse(
        max_file_size_mb=cfg.max_file_size_mb,
        max_pages_per_document=cfg.max_pages_per_document,
        high_confidence_threshold=cfg.high_confidence_threshold,
        low_confidence_threshold=cfg.low_confidence_threshold,
        unfinalized_retention_days=cfg.unfinalized_retention_days,
        active_ocr_provider=cfg.active_ocr_provider,
        available_ocr_providers=["rapidocr", "tesseract"],
        updated_at=cfg.updated_at,
    )


def update_scan_settings(
    db: Session,
    update_in: DocumentScanSettingsUpdate,
    admin_user: User,
) -> DocumentScanSettingsResponse:
    if update_in.low_confidence_threshold >= update_in.high_confidence_threshold:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Low confidence threshold must be strictly less than high confidence threshold.",
        )

    cfg = get_or_create_scan_settings(db)
    old_vals = {
        "max_file_size_mb": cfg.max_file_size_mb,
        "max_pages_per_document": cfg.max_pages_per_document,
        "high_confidence_threshold": str(cfg.high_confidence_threshold),
        "low_confidence_threshold": str(cfg.low_confidence_threshold),
        "unfinalized_retention_days": cfg.unfinalized_retention_days,
        "active_ocr_provider": cfg.active_ocr_provider,
    }

    cfg.max_file_size_mb = update_in.max_file_size_mb
    cfg.max_pages_per_document = update_in.max_pages_per_document
    cfg.high_confidence_threshold = update_in.high_confidence_threshold
    cfg.low_confidence_threshold = update_in.low_confidence_threshold
    cfg.unfinalized_retention_days = update_in.unfinalized_retention_days
    cfg.active_ocr_provider = update_in.active_ocr_provider
    cfg.updated_by = admin_user.id

    log_audit(
        db=db,
        action="DOCUMENT_SETTINGS_UPDATE",
        entity_type="DocumentScanSetting",
        entity_id="1",
        user_id=admin_user.id,
        old_value=old_vals,
        new_value={
            "max_file_size_mb": cfg.max_file_size_mb,
            "max_pages_per_document": cfg.max_pages_per_document,
            "high_confidence_threshold": str(cfg.high_confidence_threshold),
            "low_confidence_threshold": str(cfg.low_confidence_threshold),
            "unfinalized_retention_days": cfg.unfinalized_retention_days,
            "active_ocr_provider": cfg.active_ocr_provider,
        },
        reason="Administrator updated document scanning settings",
    )
    db.commit()
    db.refresh(cfg)
    return get_scan_settings_response(db)


def _check_document_access(doc: ScannedDocument, current_user: User, write_access: bool = False) -> None:
    """
    Enforces document access permissions on the backend:
    - Administrators can inspect all documents and manage unfinalized records.
    - Sales employees can access their own uploaded documents, and view finalized sale attachments.
    - No sales employee can access or modify another employee's unfinalized upload/draft.
    """
    if doc.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scanned document not found",
        )

    if current_user.role == "admin":
        return

    if doc.uploaded_by == current_user.id:
        return

    # Allow read-only viewing of an attachment already finalized onto a ledger sale
    if not write_access and doc.sale_id is not None:
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You do not have permission to access this scanned document.",
    )


def match_customers_for_extraction(
    db: Session, state: DocumentExtractionState
) -> List[CustomerMatchSuggestion]:
    """
    Compares extracted customer name, business name, TIN, and phone against active Customer records.
    Never automatically merges or silently selects uncertain matches.
    """
    ext_name = str(state.customer_info.name.value or "").strip()
    ext_comp = str(state.customer_info.company_name.value or "").strip()
    ext_tin = re.sub(r"[\s\-]", "", str(state.customer_info.tin_number.value or "").strip())
    ext_phone_tail = _normalize_phone_tail(str(state.customer_info.phone.value or ""))

    if not any([ext_name, ext_comp, ext_tin, ext_phone_tail]):
        return []

    customers = list(
        db.scalars(select(Customer).where(Customer.is_active.is_(True)).limit(300)).all()
    )
    suggestions: List[CustomerMatchSuggestion] = []

    norm_ext_name = _normalize_alnum(ext_name)
    norm_ext_comp = _normalize_alnum(ext_comp)

    for cust in customers:
        reasons: List[str] = []
        score = 0.0

        if ext_tin and cust.tin_number and re.sub(r"[\s\-]", "", cust.tin_number) == ext_tin:
            score = max(score, 0.98)
            reasons.append(f"TIN match ({cust.tin_number})")

        if ext_phone_tail and len(ext_phone_tail) >= 7:
            c_ph1 = _normalize_phone_tail(cust.phone)
            c_ph2 = _normalize_phone_tail(cust.alt_phone)
            if ext_phone_tail in (c_ph1, c_ph2):
                score = max(score, 0.95)
                reasons.append(f"Phone match ({cust.phone or cust.alt_phone})")

        if norm_ext_name:
            c_name_norm = _normalize_alnum(cust.name)
            c_comp_norm = _normalize_alnum(cust.company_name)
            sim_name = difflib.SequenceMatcher(None, norm_ext_name, c_name_norm).ratio() if c_name_norm else 0.0
            sim_comp = difflib.SequenceMatcher(None, norm_ext_name, c_comp_norm).ratio() if c_comp_norm else 0.0
            best_sim = max(sim_name, sim_comp)
            if best_sim >= 0.68:
                score = max(score, round(best_sim * 0.92, 3))
                reasons.append(f"Name similarity ({int(best_sim * 100)}%)")

        if norm_ext_comp:
            c_comp_norm = _normalize_alnum(cust.company_name)
            c_name_norm = _normalize_alnum(cust.name)
            sim_c = max(
                difflib.SequenceMatcher(None, norm_ext_comp, c_comp_norm).ratio() if c_comp_norm else 0.0,
                difflib.SequenceMatcher(None, norm_ext_comp, c_name_norm).ratio() if c_name_norm else 0.0,
            )
            if sim_c >= 0.68:
                score = max(score, round(sim_c * 0.92, 3))
                if not any("similarity" in r for r in reasons):
                    reasons.append(f"Business name similarity ({int(sim_c * 100)}%)")

        if score >= 0.58 and reasons:
            suggestions.append(
                CustomerMatchSuggestion(
                    customer_id=cust.id,
                    name=cust.name,
                    company_name=cust.company_name,
                    tin_number=cust.tin_number,
                    phone=cust.phone,
                    address=cust.address,
                    similarity_score=round(min(1.0, score), 4),
                    match_reasons=reasons,
                )
            )

    suggestions.sort(key=lambda s: s.similarity_score, reverse=True)
    return suggestions[:5]


def match_products_for_extraction(db: Session, state: DocumentExtractionState) -> None:
    """
    Compares each extracted product line description against active catalog products.
    Populates suggested_products without silently overwriting descriptions or auto-selecting uncertain matches.
    """
    if not state.items:
        return

    products = list(
        db.scalars(select(Product).where(Product.is_active.is_(True)).limit(300)).all()
    )
    if not products:
        return

    for item in state.items:
        desc_text = str(item.description.value or item.original_extracted_description or "").strip()
        norm_desc = _normalize_alnum(desc_text)
        if not norm_desc:
            item.suggested_products = []
            continue

        desc_tokens = set(re.findall(r"[a-z0-9]+", desc_text.lower()))
        matches: List[ProductMatchSuggestion] = []

        for prod in products:
            norm_prod = _normalize_alnum(prod.name)
            if not norm_prod:
                continue
            seq_ratio = difflib.SequenceMatcher(None, norm_desc, norm_prod).ratio()
            prod_tokens = set(re.findall(r"[a-z0-9]+", prod.name.lower()))
            overlap = (
                len(desc_tokens & prod_tokens) / max(1, min(len(desc_tokens), len(prod_tokens)))
                if desc_tokens and prod_tokens
                else 0.0
            )
            combined = max(seq_ratio, (seq_ratio * 0.6 + overlap * 0.4))
            if norm_desc == norm_prod:
                combined = 1.0
                reason = "Exact product name match"
            elif norm_desc in norm_prod or norm_prod in norm_desc:
                combined = max(combined, 0.86)
                reason = "Catalog name contains extracted text"
            else:
                reason = f"Description similarity ({int(combined * 100)}%)"

            if combined >= 0.48:
                matches.append(
                    ProductMatchSuggestion(
                        product_id=prod.id,
                        name=prod.name,
                        unit=prod.unit,
                        default_price=prod.default_price,
                        similarity_score=round(min(1.0, combined), 4),
                        match_reason=reason,
                    )
                )

        matches.sort(key=lambda m: m.similarity_score, reverse=True)
        item.suggested_products = matches[:4]


def detect_duplicate_sales(
    db: Session,
    doc: ScannedDocument,
    state: DocumentExtractionState,
    calculated_grand_total: Decimal,
) -> Tuple[List[DuplicateSaleCandidate], List[uuid.UUID]]:
    """
    Checks for potential duplicate transactions across:
      1. FS No.
      2. Paper receipt number / Invoice reference
      3. Existing Sale Number (DL-YYYY-XXXX)
      4. Selected/matched Customer + Transaction Date
      5. Similar Grand Total + overlapping product description
      6. Exact file SHA-256 hash match on another finalized ScannedDocument
    """
    candidates_map: Dict[uuid.UUID, Tuple[Sale, List[str]]] = {}

    fs_no = str(state.document_info.fs_number.value or "").strip()
    receipt_no = str(state.document_info.paper_receipt_number.value or "").strip()
    inv_no = str(state.document_info.invoice_number.value or "").strip()

    def _add_candidate(s: Sale, reason: str):
        if doc.sale_id and s.id == doc.sale_id:
            return
        if s.id not in candidates_map:
            candidates_map[s.id] = (s, [reason])
        elif reason not in candidates_map[s.id][1]:
            candidates_map[s.id][1].append(reason)

    base_opts = [joinedload(Sale.customer), selectinload(Sale.items)]

    # 1. FS No. match
    if fs_no:
        fs_matches = db.scalars(
            select(Sale)
            .where(func.lower(Sale.fs_number) == fs_no.lower())
            .options(*base_opts)
            .limit(10)
        ).all()
        for s in fs_matches:
            _add_candidate(s, f"Same FS No. ({s.fs_number})")

    # 2. Paper receipt / invoice / Sale Number match
    ref_values = {v.lower() for v in (receipt_no, inv_no) if v}
    if ref_values:
        ref_matches = db.scalars(
            select(Sale)
            .where(
                or_(
                    func.lower(Sale.paper_receipt_number).in_(ref_values),
                    func.lower(Sale.sale_number).in_(ref_values),
                )
            )
            .options(*base_opts)
            .limit(10)
        ).all()
        for s in ref_matches:
            if s.sale_number.lower() in ref_values:
                _add_candidate(s, f"Matches existing Sales ID ({s.sale_number})")
            else:
                _add_candidate(s, f"Same Paper Receipt / Reference ({s.paper_receipt_number})")

    # 3. Customer + Transaction Date match
    target_cust_id = state.selected_customer_id
    doc_date_str = str(state.document_info.document_date.value or "").strip()
    parsed_date = None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", doc_date_str):
        try:
            parsed_date = datetime.strptime(doc_date_str, "%Y-%m-%d").date()
        except ValueError:
            parsed_date = None

    if target_cust_id and parsed_date:
        day_start = datetime(parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=timezone.utc) - timedelta(hours=6)
        day_end = day_start + timedelta(hours=36)
        cust_date_matches = db.scalars(
            select(Sale)
            .where(
                Sale.customer_id == target_cust_id,
                Sale.sale_date >= day_start,
                Sale.sale_date <= day_end,
            )
            .options(*base_opts)
            .limit(10)
        ).all()
        for s in cust_date_matches:
            if s.sale_date.date() == parsed_date:
                _add_candidate(s, f"Same customer and transaction date ({doc_date_str})")

    # 4. Similar Grand Total + similar product description
    if calculated_grand_total > Decimal("0.00"):
        low_gt = calculated_grand_total - Decimal("1.00")
        high_gt = calculated_grand_total + Decimal("1.00")
        tot_matches = db.scalars(
            select(Sale)
            .where(Sale.grand_total >= low_gt, Sale.grand_total <= high_gt)
            .options(*base_opts)
            .order_by(desc(Sale.sale_date))
            .limit(15)
        ).all()
        ext_item_norms = {
            _normalize_alnum(str(it.description.value or ""))
            for it in state.items
            if it.description.value
        }
        ext_item_norms.discard("")
        for s in tot_matches:
            sale_item_norms = {_normalize_alnum(si.description_snapshot) for si in s.items}
            sale_item_norms.discard("")
            has_item_overlap = any(
                difflib.SequenceMatcher(None, a, b).ratio() >= 0.75
                for a in ext_item_norms
                for b in sale_item_norms
            )
            if has_item_overlap:
                _add_candidate(
                    s,
                    f"Matching product items and Grand Total ({s.grand_total:,.2f} ETB)",
                )

    # 5. Identical uploaded file SHA-256 hash on another document
    page_hashes = [p.sha256_hash for p in doc.pages if p.sha256_hash]
    dup_doc_ids: List[uuid.UUID] = []
    if page_hashes:
        dup_pages = db.scalars(
            select(ScannedDocumentPage)
            .join(ScannedDocument, ScannedDocumentPage.document_id == ScannedDocument.id)
            .where(
                ScannedDocumentPage.sha256_hash.in_(page_hashes),
                ScannedDocumentPage.document_id != doc.id,
                ScannedDocument.is_deleted.is_(False),
            )
            .options(joinedload(ScannedDocumentPage.document))
            .limit(10)
        ).all()
        for dp in dup_pages:
            if dp.document_id not in dup_doc_ids:
                dup_doc_ids.append(dp.document_id)
            if dp.document and dp.document.sale_id:
                existing_sale = db.scalar(
                    select(Sale)
                    .where(Sale.id == dp.document.sale_id)
                    .options(*base_opts)
                )
                if existing_sale:
                    _add_candidate(existing_sale, "Identical document file was already confirmed for this sale")

    candidates = [
        DuplicateSaleCandidate(
            sale_id=s.id,
            sale_number=s.sale_number,
            fs_number=s.fs_number,
            paper_receipt_number=s.paper_receipt_number,
            customer_name=s.customer.name if s.customer else "Walk-in Customer",
            sale_date=s.sale_date,
            grand_total=s.grand_total,
            payment_status=s.payment_status,
            match_reasons=reasons,
        )
        for s, reasons in candidates_map.values()
    ]
    candidates.sort(key=lambda c: c.sale_date, reverse=True)
    return candidates[:8], dup_doc_ids


def validate_extraction_state(
    db: Session,
    doc: ScannedDocument,
    state: DocumentExtractionState,
) -> DocumentValidationSummary:
    """
    Performs Delgone VAT-inclusive financial math (Decimal, 2-decimal rounding),
    compares extracted vs calculated figures, flags missing/low-confidence/unreadable fields,
    and runs duplicate detection without silently overwriting extracted values.
    """
    discrepancies: List[ValidationDiscrepancy] = []
    attention_fields: List[str] = []
    blocking_reasons: List[str] = []

    def _check_field_attention(path: str, fld_status: str, required: bool = False, label: str = ""):
        if fld_status in ("low", "unreadable", "invalid"):
            attention_fields.append(path)
        elif fld_status == "missing" and required:
            attention_fields.append(path)

    # 1. Document & Customer mandatory/attention checks
    fs_val = str(state.document_info.fs_number.value or "").strip()
    if not fs_val:
        blocking_reasons.append("FS No. (Customs Fiscal Reference) is missing and must be entered.")
        attention_fields.append("document_info.fs_number")
    else:
        _check_field_attention("document_info.fs_number", state.document_info.fs_number.status, True)

    _check_field_attention("document_info.document_date", state.document_info.document_date.status)
    _check_field_attention("document_info.paper_receipt_number", state.document_info.paper_receipt_number.status)

    # Buyer TIN validation (9-12 digits mandatory per Delgone counter policy)
    tin_raw = str(state.customer_info.tin_number.value or "").strip()
    # If existing customer selected and TIN blank on scan, allow customer's profile TIN to satisfy if filled in UI,
    # otherwise validate tin_raw
    clean_tin = re.sub(r"[\s\-]", "", tin_raw)
    if not clean_tin:
        blocking_reasons.append("Buyer TIN Number is mandatory (9–12 digits).")
        attention_fields.append("customer_info.tin_number")
    elif not re.match(r"^\d{9,12}$", clean_tin):
        blocking_reasons.append(f"Buyer TIN '{tin_raw}' is invalid; must be 9–12 digits.")
        attention_fields.append("customer_info.tin_number")
    else:
        _check_field_attention("customer_info.tin_number", state.customer_info.tin_number.status)

    # Customer resolution check
    if not state.is_walk_in and not state.selected_customer_id and not state.create_new_customer:
        blocking_reasons.append(
            "Select an existing customer match, choose 'Create New Customer', or mark as 'Walk-in Customer'."
        )
        attention_fields.append("customer_info.name")
    elif state.create_new_customer and not str(state.customer_info.name.value or "").strip():
        blocking_reasons.append("Customer Name is required when creating a new customer.")
        attention_fields.append("customer_info.name")

    # 2. Line Items Validation & Gross VAT-Inclusive Sum
    gross_inclusive = Decimal("0.00")
    if not state.items:
        blocking_reasons.append("At least one product line item is required.")
        attention_fields.append("items")

    for idx, line in enumerate(state.items):
        prefix = f"items.{idx}"
        desc_str = str(line.description.value or "").strip()
        if not desc_str:
            blocking_reasons.append(f"Line #{idx + 1}: Product description is missing.")
            attention_fields.append(f"{prefix}.description")
        else:
            _check_field_attention(f"{prefix}.description", line.description.status)

        qty_dec = _safe_decimal(line.quantity.value)
        if qty_dec is None or qty_dec <= Decimal("0") or line.quantity.status == "unreadable":
            blocking_reasons.append(f"Line #{idx + 1}: Quantity is missing, unreadable, or not greater than zero.")
            attention_fields.append(f"{prefix}.quantity")

        price_dec = _safe_decimal(line.unit_price.value)
        if price_dec is None or price_dec < Decimal("0.00") or line.unit_price.status == "unreadable":
            blocking_reasons.append(f"Line #{idx + 1}: Unit price is missing, unreadable, or negative.")
            attention_fields.append(f"{prefix}.unit_price")

        line_disc_dec = _safe_decimal(line.discount.value) or Decimal("0.00")
        if line_disc_dec < Decimal("0.00"):
            blocking_reasons.append(f"Line #{idx + 1}: Line discount cannot be negative.")
            attention_fields.append(f"{prefix}.discount")

        if qty_dec is not None and qty_dec > 0 and price_dec is not None and price_dec >= 0:
            calc_line = round_currency(qty_dec * price_dec - line_disc_dec)
            gross_inclusive += calc_line

            stated_line_tot = _safe_decimal(line.line_total.value)
            if line.line_total.status == "unreadable":
                attention_fields.append(f"{prefix}.line_total")
                discrepancies.append(
                    ValidationDiscrepancy(
                        code="LINE_TOTAL_UNREADABLE",
                        severity="warning",
                        field_path=f"{prefix}.line_total",
                        stated_value=str(line.line_total.raw_text or "?"),
                        calculated_value=f"{calc_line:.2f}",
                        message=f"Line #{idx + 1} ({desc_str}): Printed line total could not be read clearly; calculated {calc_line:,.2f} ETB.",
                    )
                )
            elif stated_line_tot is not None and abs(stated_line_tot - calc_line) > Decimal("0.02"):
                attention_fields.append(f"{prefix}.line_total")
                discrepancies.append(
                    ValidationDiscrepancy(
                        code="LINE_TOTAL_MISMATCH",
                        severity="warning",
                        field_path=f"{prefix}.line_total",
                        stated_value=f"{stated_line_tot:.2f}",
                        calculated_value=f"{calc_line:.2f}",
                        message=(
                            f"Line #{idx + 1} ({desc_str}): Quantity × Unit Price = {calc_line:,.2f} ETB, "
                            f"but document states Line Total = {stated_line_tot:,.2f} ETB."
                        ),
                    )
                )

    gross_inclusive = round_currency(gross_inclusive)

    # 3. Sale-level Discount & VAT-Inclusive Extraction Formula
    sale_discount = _safe_decimal(state.financial_info.discount.value) or Decimal("0.00")
    sale_discount = round_currency(max(Decimal("0.00"), sale_discount))
    if sale_discount > gross_inclusive and gross_inclusive > Decimal("0.00"):
        blocking_reasons.append(
            f"Discount ({sale_discount:,.2f} ETB) cannot exceed total items amount ({gross_inclusive:,.2f} ETB)."
        )
        attention_fields.append("financial_info.discount")

    # Delgone 15% VAT-inclusive extraction formula:
    # Grand Total (VAT-inclusive) = gross_inclusive - discount
    # Subtotal (excl. VAT) = Grand Total / 1.15
    # VAT (15%) = Grand Total - Subtotal
    vat_rate = Decimal("0.1500")
    calc_grand_total = max(Decimal("0.00"), round_currency(gross_inclusive - sale_discount))
    calc_subtotal_excl_vat = round_currency(calc_grand_total / Decimal("1.15"))
    calc_vat_amount = round_currency(calc_grand_total - calc_subtotal_excl_vat)

    # 4. Check Stated VAT Rate & Pricing Treatment Warnings
    stated_rate = _safe_decimal(state.financial_info.vat_rate.value)
    if stated_rate is not None:
        # Normalize percentage like 15 -> 0.15 if entered as whole number
        norm_rate = stated_rate / Decimal("100") if stated_rate > Decimal("1") else stated_rate
        if abs(norm_rate - Decimal("0.15")) > Decimal("0.003"):
            attention_fields.append("financial_info.vat_rate")
            discrepancies.append(
                ValidationDiscrepancy(
                    code="NON_STANDARD_VAT_RATE",
                    severity="warning",
                    field_path="financial_info.vat_rate",
                    stated_value=f"{(norm_rate * 100):.2f}%",
                    calculated_value="15.00%",
                    message=(
                        f"Document states a VAT rate of {(norm_rate * 100):.2f}%, whereas Delgone's ledger applies "
                        f"15% VAT-inclusive extraction."
                    ),
                )
            )

    # 5. Compare Stated Grand Total, Subtotal, and VAT against Calculated VAT-Inclusive Values
    stated_gt = _safe_decimal(state.financial_info.grand_total.value)
    stated_sub = _safe_decimal(state.financial_info.subtotal.value)
    stated_vat = _safe_decimal(state.financial_info.vat_amount.value)

    if state.financial_info.grand_total.status == "unreadable":
        attention_fields.append("financial_info.grand_total")
        discrepancies.append(
            ValidationDiscrepancy(
                code="GRAND_TOTAL_UNREADABLE",
                severity="warning",
                field_path="financial_info.grand_total",
                stated_value=str(state.financial_info.grand_total.raw_text or "?"),
                calculated_value=f"{calc_grand_total:.2f}",
                message="Document's stated Grand Total is unreadable and requires employee verification.",
            )
        )
    elif stated_gt is not None and abs(stated_gt - calc_grand_total) > Decimal("0.05"):
        attention_fields.append("financial_info.grand_total")
        # Detect specific case: document listed VAT-exclusive unit prices in table
        is_vat_excl_table = (
            stated_sub is not None
            and stated_vat is not None
            and abs(gross_inclusive - stated_sub) <= Decimal("0.05")
            and abs((stated_sub - sale_discount) + stated_vat - stated_gt) <= Decimal("0.05")
        )
        explanation = (
            f"Printed line prices appear to be VAT-exclusive (summing to {gross_inclusive:,.2f} ETB before +{stated_vat:,.2f} ETB VAT = {stated_gt:,.2f} ETB). "
            f"Click 'Convert Line Prices to VAT-Inclusive (× 1.15)' so the ledger Grand Total equals {stated_gt:,.2f} ETB without adding VAT twice."
            if is_vat_excl_table
            else f"Calculated VAT-inclusive Grand Total from line items is {calc_grand_total:,.2f} ETB, which differs from the document's stated Grand Total of {stated_gt:,.2f} ETB."
        )
        discrepancies.append(
            ValidationDiscrepancy(
                code="VAT_EXCLUSIVE_TABLE_PRICES" if is_vat_excl_table else "GRAND_TOTAL_MISMATCH",
                severity="warning",
                field_path="financial_info.grand_total",
                stated_value=f"{stated_gt:.2f}",
                calculated_value=f"{calc_grand_total:.2f}",
                message=explanation,
            )
        )

    if stated_sub is not None and abs(stated_sub - calc_subtotal_excl_vat) > Decimal("0.05"):
        # Avoid redundant noise if stated_sub == calc_grand_total when document has no separate VAT breakdown,
        # still report clearly so employee sees exact VAT extraction comparison
        attention_fields.append("financial_info.subtotal")
        discrepancies.append(
            ValidationDiscrepancy(
                code="SUBTOTAL_MISMATCH",
                severity="warning",
                field_path="financial_info.subtotal",
                stated_value=f"{stated_sub:.2f}",
                calculated_value=f"{calc_subtotal_excl_vat:.2f}",
                message=(
                    f"Extracted VAT-exclusive Subtotal is {calc_subtotal_excl_vat:,.2f} ETB "
                    f"({calc_grand_total:,.2f} / 1.15), while document states Subtotal = {stated_sub:,.2f} ETB."
                ),
            )
        )

    if stated_vat is not None and abs(stated_vat - calc_vat_amount) > Decimal("0.05"):
        attention_fields.append("financial_info.vat_amount")
        discrepancies.append(
            ValidationDiscrepancy(
                code="VAT_AMOUNT_MISMATCH",
                severity="warning",
                field_path="financial_info.vat_amount",
                stated_value=f"{stated_vat:.2f}",
                calculated_value=f"{calc_vat_amount:.2f}",
                message=(
                    f"Extracted 15% VAT is {calc_vat_amount:,.2f} ETB, while document states VAT = {stated_vat:,.2f} ETB."
                ),
            )
        )

    # 6. Payment & Outstanding Balance Validation
    stated_paid = _safe_decimal(state.financial_info.amount_paid.value)
    active_paid = (
        round_currency(stated_paid)
        if (state.record_payment_confirmed and stated_paid is not None and state.payment_method_selected != "credit")
        else Decimal("0.00")
    )
    if stated_paid is not None and stated_paid > calc_grand_total + Decimal("0.01"):
        if state.record_payment_confirmed:
            blocking_reasons.append(
                f"Confirmed payment amount ({stated_paid:,.2f} ETB) cannot exceed Grand Total ({calc_grand_total:,.2f} ETB)."
            )
        else:
            discrepancies.append(
                ValidationDiscrepancy(
                    code="PAID_EXCEEDS_TOTAL",
                    severity="warning",
                    field_path="financial_info.amount_paid",
                    stated_value=f"{stated_paid:.2f}",
                    calculated_value=f"{calc_grand_total:.2f}",
                    message=f"Stated Amount Paid ({stated_paid:,.2f} ETB) exceeds calculated Grand Total ({calc_grand_total:,.2f} ETB).",
                )
            )
        attention_fields.append("financial_info.amount_paid")

    if state.record_payment_confirmed and state.payment_method_selected != "credit":
        if stated_paid is None or stated_paid <= Decimal("0.00"):
            blocking_reasons.append(
                "Enter a valid Amount Paid greater than 0.00 ETB when 'Record Payment' is enabled, or switch to Credit."
            )
            attention_fields.append("financial_info.amount_paid")

    calc_balance = max(Decimal("0.00"), round_currency(calc_grand_total - active_paid))
    stated_bal = _safe_decimal(state.financial_info.outstanding_balance.value)
    if stated_bal is not None:
        expected_doc_bal = max(
            Decimal("0.00"),
            round_currency(calc_grand_total - (stated_paid or Decimal("0.00"))),
        )
        if abs(stated_bal - expected_doc_bal) > Decimal("0.05"):
            attention_fields.append("financial_info.outstanding_balance")
            discrepancies.append(
                ValidationDiscrepancy(
                    code="BALANCE_MISMATCH",
                    severity="warning",
                    field_path="financial_info.outstanding_balance",
                    stated_value=f"{stated_bal:.2f}",
                    calculated_value=f"{expected_doc_bal:.2f}",
                    message=(
                        f"Stated Outstanding Balance ({stated_bal:,.2f} ETB) differs from "
                        f"Grand Total minus Amount Paid ({expected_doc_bal:,.2f} ETB)."
                    ),
                )
            )

    # 7. Duplicate Detection
    duplicate_candidates, dup_doc_ids = detect_duplicate_sales(
        db=db,
        doc=doc,
        state=state,
        calculated_grand_total=calc_grand_total,
    )

    has_fin_disc = len(discrepancies) > 0
    has_unack_disc = has_fin_disc and not state.acknowledged_discrepancies
    has_unack_dups = len(duplicate_candidates) > 0 and not state.acknowledged_duplicates

    dedup_attention = list(dict.fromkeys(attention_fields))
    has_blocking = len(blocking_reasons) > 0 or has_unack_disc or has_unack_dups

    return DocumentValidationSummary(
        calculated_gross_inclusive=gross_inclusive,
        calculated_discount=sale_discount,
        calculated_subtotal_excl_vat=calc_subtotal_excl_vat,
        calculated_vat_rate=vat_rate,
        calculated_vat_amount=calc_vat_amount,
        calculated_grand_total=calc_grand_total,
        calculated_amount_paid=active_paid,
        calculated_outstanding_balance=calc_balance,
        discrepancies=discrepancies,
        duplicate_candidates=duplicate_candidates,
        duplicate_document_ids=dup_doc_ids,
        attention_fields=dedup_attention,
        has_financial_discrepancy=has_fin_disc,
        has_unacknowledged_discrepancy=has_unack_disc,
        has_unacknowledged_duplicates=has_unack_dups,
        has_blocking_errors=has_blocking,
        blocking_reasons=blocking_reasons,
    )


def _load_document_or_404(db: Session, document_id: uuid.UUID) -> ScannedDocument:
    doc = db.scalar(
        select(ScannedDocument)
        .where(ScannedDocument.id == document_id)
        .options(
            selectinload(ScannedDocument.pages),
            joinedload(ScannedDocument.uploader),
            joinedload(ScannedDocument.sale),
        )
    )
    if not doc or doc.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scanned document not found",
        )
    return doc


def build_document_detail_response(doc: ScannedDocument) -> ScannedDocumentDetailResponse:
    pages_res = [
        ScannedDocumentPageResponse(
            id=p.id,
            document_id=p.document_id,
            page_number=p.page_number,
            original_filename=p.original_filename,
            mime_type=p.mime_type,
            file_size_bytes=p.file_size_bytes,
            width_px=p.width_px,
            height_px=p.height_px,
            rotation_degrees=p.rotation_degrees,
            preview_url=f"/documents/{doc.id}/pages/{p.id}/preview?v={p.rotation_degrees}_{p.width_px}x{p.height_px}",
            original_url=f"/documents/{doc.id}/pages/{p.id}/original",
            created_at=p.created_at,
        )
        for p in sorted(doc.pages, key=lambda x: x.page_number)
    ]

    extracted_state = (
        DocumentExtractionState.model_validate(doc.extracted_data)
        if doc.extracted_data
        else None
    )
    reviewed_state = (
        DocumentExtractionState.model_validate(doc.reviewed_data)
        if doc.reviewed_data
        else None
    )
    active_state = reviewed_state or extracted_state
    val_summary = (
        DocumentValidationSummary.model_validate(doc.validation_summary)
        if doc.validation_summary
        else None
    )

    ocr_regions: List[OCRTextRegion] = []
    if isinstance(doc.raw_ocr_payload, list):
        for r in doc.raw_ocr_payload:
            try:
                ocr_regions.append(OCRTextRegion.model_validate(r))
            except Exception:
                pass

    return ScannedDocumentDetailResponse(
        id=doc.id,
        status=doc.status,  # type: ignore
        is_draft=doc.is_draft,
        ocr_provider=doc.ocr_provider,
        document_type_detected=doc.document_type_detected,
        page_count=doc.page_count,
        total_size_bytes=doc.total_size_bytes,
        extracted_data=extracted_state,
        reviewed_data=reviewed_state,
        active_data=active_state,
        validation_summary=val_summary,
        ocr_regions=ocr_regions,
        error_message=doc.error_message,
        sale_id=doc.sale_id,
        sale_number=doc.sale.sale_number if doc.sale else None,
        uploaded_by=doc.uploaded_by,
        uploaded_by_name=doc.uploader.full_name if doc.uploader else "Unknown",
        processed_by=doc.processed_by,
        confirmed_by=doc.confirmed_by,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        processed_at=doc.processed_at,
        confirmed_at=doc.confirmed_at,
        pages=pages_res,
    )


async def upload_scanned_document(
    db: Session,
    files: List[UploadFile],
    current_user: User,
    existing_document_id: Optional[uuid.UUID] = None,
) -> ScannedDocumentDetailResponse:
    """
    Uploads one or more document images or multi-page PDFs into a new or existing unconfirmed ScannedDocument.
    Validates magic bytes, file sizes, and page limits. Never finalizes any financial transaction.
    """
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide at least one image (JPG/PNG) or PDF file.",
        )

    cfg = get_or_create_scan_settings(db)

    if existing_document_id:
        doc = _load_document_or_404(db, existing_document_id)
        _check_document_access(doc, current_user, write_access=True)
        if doc.sale_id is not None or doc.status == "saved":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot modify pages of a document already confirmed into a finalized sale.",
            )
    else:
        doc = ScannedDocument(
            status="uploaded",
            is_draft=False,
            page_count=0,
            total_size_bytes=0,
            uploaded_by=current_user.id,
        )
        db.add(doc)
        db.flush()

    current_pages = len(doc.pages) if existing_document_id else 0
    remaining_budget = cfg.max_pages_per_document - current_pages
    if remaining_budget <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Document already has the maximum allowed {cfg.max_pages_per_document} pages.",
        )

    added_assets = []
    try:
        for upload in files:
            raw_bytes = await upload.read()
            assets = ingest_uploaded_file(
                raw_bytes=raw_bytes,
                original_filename=upload.filename,
                max_file_size_mb=cfg.max_file_size_mb,
                remaining_page_budget=remaining_budget - len(added_assets),
            )
            added_assets.extend(assets)
    except Exception:
        for a in added_assets:
            delete_stored_file_quietly(a.storage_key)
            delete_stored_file_quietly(a.preview_storage_key)
        raise

    next_page_num = current_pages + 1
    added_bytes = 0
    for asset in added_assets:
        page_row = ScannedDocumentPage(
            document_id=doc.id,
            page_number=next_page_num,
            original_filename=asset.original_filename,
            mime_type=asset.mime_type,
            storage_key=asset.storage_key,
            preview_storage_key=asset.preview_storage_key,
            file_size_bytes=asset.file_size_bytes,
            width_px=asset.width_px,
            height_px=asset.height_px,
            rotation_degrees=0,
            sha256_hash=asset.sha256_hash,
            original_bytes=asset.original_bytes,
            preview_bytes=asset.preview_bytes,
        )
        db.add(page_row)
        next_page_num += 1
        added_bytes += asset.file_size_bytes

    doc.page_count = current_pages + len(added_assets)
    doc.total_size_bytes = (doc.total_size_bytes or 0) + added_bytes
    if doc.status not in ("uploaded",):
        doc.status = "uploaded"

    log_audit(
        db=db,
        action="DOCUMENT_UPLOAD",
        entity_type="ScannedDocument",
        entity_id=str(doc.id),
        user_id=current_user.id,
        new_value={
            "page_count": doc.page_count,
            "total_size_bytes": doc.total_size_bytes,
        },
        reason="Employee uploaded document for scanning",
    )
    db.commit()
    refreshed = _load_document_or_404(db, doc.id)
    return build_document_detail_response(refreshed)


async def replace_document_page(
    db: Session,
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    file: UploadFile,
    current_user: User,
) -> ScannedDocumentDetailResponse:
    """Replaces a single page image/PDF before finalizing."""
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=True)
    if doc.sale_id is not None or doc.status == "saved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot replace a page on a finalized sale attachment.",
        )

    target_page = next((p for p in doc.pages if p.id == page_id), None)
    if not target_page:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document page not found",
        )

    cfg = get_or_create_scan_settings(db)
    raw_bytes = await file.read()
    assets = ingest_uploaded_file(
        raw_bytes=raw_bytes,
        original_filename=file.filename,
        max_file_size_mb=cfg.max_file_size_mb,
        remaining_page_budget=1,
    )
    asset = assets[0]

    old_orig = target_page.storage_key
    old_prev = target_page.preview_storage_key
    old_size = target_page.file_size_bytes

    target_page.original_filename = asset.original_filename
    target_page.mime_type = asset.mime_type
    target_page.storage_key = asset.storage_key
    target_page.preview_storage_key = asset.preview_storage_key
    target_page.file_size_bytes = asset.file_size_bytes
    target_page.width_px = asset.width_px
    target_page.height_px = asset.height_px
    target_page.rotation_degrees = 0
    target_page.sha256_hash = asset.sha256_hash
    target_page.original_bytes = asset.original_bytes
    target_page.preview_bytes = asset.preview_bytes

    doc.total_size_bytes = max(0, (doc.total_size_bytes or 0) - old_size + asset.file_size_bytes)
    doc.status = "uploaded"

    db.commit()
    delete_stored_file_quietly(old_orig)
    delete_stored_file_quietly(old_prev)

    return build_document_detail_response(_load_document_or_404(db, doc.id))


def transform_document_page(
    db: Session,
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    transform_in: PageTransformInput,
    current_user: User,
) -> ScannedDocumentDetailResponse:
    """Rotates or crops a page preview before OCR processing."""
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=True)
    if doc.sale_id is not None or doc.status == "saved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot edit a page attached to a finalized sale.",
        )

    target_page = next((p for p in doc.pages if p.id == page_id), None)
    if not target_page:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document page not found",
        )

    new_w, new_h, delta_rot, new_prev_bytes = transform_page_preview(
        preview_storage_key=target_page.preview_storage_key,
        rotate_degrees=transform_in.rotate_degrees,
        crop_box=transform_in.crop_box,
        fallback_bytes=target_page.preview_bytes,
    )
    target_page.width_px = new_w
    target_page.height_px = new_h
    target_page.rotation_degrees = (target_page.rotation_degrees + delta_rot) % 360
    target_page.preview_bytes = new_prev_bytes
    db.commit()

    return build_document_detail_response(_load_document_or_404(db, doc.id))


def remove_document_page(
    db: Session,
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    current_user: User,
) -> ScannedDocumentDetailResponse:
    """Removes a single page from a multi-page upload before processing/confirming."""
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=True)
    if doc.sale_id is not None or doc.status == "saved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove pages from a finalized sale attachment.",
        )
    if len(doc.pages) <= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove the only page; delete or replace the document instead.",
        )

    target_page = next((p for p in doc.pages if p.id == page_id), None)
    if not target_page:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document page not found",
        )

    old_orig = target_page.storage_key
    old_prev = target_page.preview_storage_key
    doc.total_size_bytes = max(0, (doc.total_size_bytes or 0) - target_page.file_size_bytes)

    db.delete(target_page)
    db.flush()

    remaining = sorted(
        [p for p in doc.pages if p.id != page_id],
        key=lambda x: x.page_number,
    )
    for idx, p in enumerate(remaining, start=1):
        p.page_number = idx
    doc.page_count = len(remaining)
    db.commit()

    delete_stored_file_quietly(old_orig)
    delete_stored_file_quietly(old_prev)
    return build_document_detail_response(_load_document_or_404(db, doc.id))


def process_scanned_document_ocr(
    db: Session,
    document_id: uuid.UUID,
    current_user: User,
) -> ScannedDocumentDetailResponse:
    """
    Runs OCR across all pages of the ScannedDocument, parses structured fields,
    matches catalog products & customers, runs VAT-inclusive validation and duplicate checks,
    and transitions status to 'review_required' or 'ready_for_confirmation' (or 'failed' on error).
    Never logs sensitive extracted document contents.
    """
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=True)

    if doc.sale_id is not None or doc.status == "saved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This document has already been confirmed and linked to a finalized sale.",
        )

    if not doc.pages:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Document contains no uploaded pages to process.",
        )

    cfg = get_or_create_scan_settings(db)
    doc.status = "processing"
    doc.error_message = None
    doc.processed_by = current_user.id
    db.commit()

    try:
        provider = get_ocr_provider(cfg.active_ocr_provider)
        page_results: List[OCRPageResult] = []
        serialized_regions: List[dict] = []

        for page in sorted(doc.pages, key=lambda x: x.page_number):
            prev_path = ensure_file_cached(page.preview_storage_key, page.preview_bytes)
            with Image.open(prev_path) as pil_img:
                page_ocr = provider.recognize_image(
                    pil_img.convert("RGB"), page_number=page.page_number
                )

            # If auto-orientation detected a 90/180/270 rotation, upright the stored preview
            # so bounding boxes align 1:1 with what the employee sees on the Review Screen!
            if page_ocr.detected_rotation in (90, 180, 270):
                new_w, new_h, delta, new_prev_bytes = transform_page_preview(
                    page.preview_storage_key,
                    rotate_degrees=page_ocr.detected_rotation,
                    fallback_bytes=page.preview_bytes,
                )
                page.width_px = new_w
                page.height_px = new_h
                page.rotation_degrees = (page.rotation_degrees + delta) % 360
                page.preview_bytes = new_prev_bytes

            # Hybrid PDF fallback if visual OCR returned zero regions on a digital PDF
            if not page_ocr.regions and page.mime_type == "application/pdf":
                orig_pdf_path = ensure_file_cached(page.storage_key, page.original_bytes)
                pdf_regs = extract_embedded_pdf_regions(orig_pdf_path, page.page_number)
                if pdf_regs:
                    page_ocr = OCRPageResult(
                        page_number=page.page_number,
                        regions=pdf_regs,
                        average_confidence=0.98,
                        detected_rotation=0,
                        provider_used=f"{provider.provider_name}+pypdf",
                    )

            page_results.append(page_ocr)
            for reg in page_ocr.regions:
                serialized_regions.append(
                    OCRTextRegion(
                        page_number=reg.page_number,
                        text=reg.text,
                        confidence=reg.confidence,
                        bbox=BoundingBox(
                            page_number=reg.page_number,
                            x=reg.x,
                            y=reg.y,
                            width=reg.width,
                            height=reg.height,
                        ),
                    ).model_dump(mode="json")
                )

        total_regions = sum(len(pr.regions) for pr in page_results)
        if total_regions == 0:
            doc.status = "failed"
            doc.ocr_provider = provider.provider_name
            doc.error_message = (
                "No readable text could be detected on the uploaded document. "
                "The image may be blank, severely blurred, or obstructed. "
                "You can rotate/replace the image and retry, or proceed with manual entry."
            )
            doc.processed_at = datetime.now(timezone.utc)
            db.commit()
            return build_document_detail_response(_load_document_or_404(db, doc.id))

        # Parse OCR regions into structured extraction state
        high_th = float(cfg.high_confidence_threshold)
        low_th = float(cfg.low_confidence_threshold)
        extracted_state = parse_ocr_pages_to_extraction(
            page_results=page_results,
            high_threshold=high_th,
            low_threshold=low_th,
        )

        # Match against existing Customer & Product catalogs (suggestions only — never auto-select uncertain)
        extracted_state.suggested_customers = match_customers_for_extraction(db, extracted_state)
        match_products_for_extraction(db, extracted_state)

        # Run financial & duplicate validation
        val_summary = validate_extraction_state(db, doc, extracted_state)

        doc.ocr_provider = provider.provider_name
        doc.document_type_detected = (
            str(extracted_state.document_info.document_type.value)
            if extracted_state.document_info.document_type.value
            else None
        )
        doc.raw_ocr_payload = serialized_regions
        doc.extracted_data = extracted_state.model_dump(mode="json")
        doc.reviewed_data = extracted_state.model_dump(mode="json")
        doc.validation_summary = val_summary.model_dump(mode="json")
        doc.processed_at = datetime.now(timezone.utc)

        # Transition through extraction_completed -> review_required / ready_for_confirmation
        if val_summary.has_blocking_errors or len(val_summary.attention_fields) > 0:
            doc.status = "review_required"
        else:
            doc.status = "ready_for_confirmation"

        log_audit(
            db=db,
            action="DOCUMENT_OCR_PROCESSED",
            entity_type="ScannedDocument",
            entity_id=str(doc.id),
            user_id=current_user.id,
            new_value={
                "status": doc.status,
                "ocr_provider": doc.ocr_provider,
                "page_count": doc.page_count,
                "items_extracted": len(extracted_state.items),
                "has_discrepancy": val_summary.has_financial_discrepancy,
            },
            reason="Automated OCR extraction completed",
        )
        db.commit()
        return build_document_detail_response(_load_document_or_404(db, doc.id))

    except OCRProcessingError as ocr_err:
        doc.status = "failed"
        doc.error_message = str(ocr_err)
        doc.processed_at = datetime.now(timezone.utc)
        db.commit()
        return build_document_detail_response(_load_document_or_404(db, doc.id))
    except Exception as exc:
        logger.error("OCR pipeline error for document %s: %s", str(doc.id), type(exc).__name__)
        doc.status = "failed"
        doc.error_message = (
            "Document text extraction encountered an unexpected processing error. "
            "Please retry or enter fields manually."
        )
        doc.processed_at = datetime.now(timezone.utc)
        db.commit()
        return build_document_detail_response(_load_document_or_404(db, doc.id))


def update_document_review(
    db: Session,
    document_id: uuid.UUID,
    review_in: DocumentReviewUpdateInput,
    current_user: User,
) -> ScannedDocumentDetailResponse:
    """
    Saves employee edits / draft state, refreshes catalog suggestions & financial validation,
    and updates status to 'review_required' or 'ready_for_confirmation'.
    """
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=True)

    if doc.sale_id is not None or doc.status == "saved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This document is already finalized and linked to a sale.",
        )

    state = review_in.reviewed_data
    state.suggested_customers = match_customers_for_extraction(db, state)
    match_products_for_extraction(db, state)

    # If an existing customer was selected and buyer TIN is still empty, populate from selected customer if available
    if state.selected_customer_id and not str(state.customer_info.tin_number.value or "").strip():
        sel_cust = db.scalar(select(Customer).where(Customer.id == state.selected_customer_id))
        if sel_cust and sel_cust.tin_number:
            state.customer_info.tin_number.value = sel_cust.tin_number
            state.customer_info.tin_number.status = "manual"

    val_summary = validate_extraction_state(db, doc, state)

    doc.reviewed_data = state.model_dump(mode="json")
    doc.validation_summary = val_summary.model_dump(mode="json")
    if review_in.save_as_draft:
        doc.is_draft = True

    doc.status = (
        "review_required"
        if val_summary.has_blocking_errors
        else "ready_for_confirmation"
    )

    if review_in.save_as_draft:
        log_audit(
            db=db,
            action="DOCUMENT_DRAFT_SAVE",
            entity_type="ScannedDocument",
            entity_id=str(doc.id),
            user_id=current_user.id,
            new_value={"status": doc.status, "is_draft": True},
            reason="Employee saved scanned document review as draft",
        )

    db.commit()
    return build_document_detail_response(_load_document_or_404(db, doc.id))


def confirm_document_and_create_sale(
    db: Session,
    document_id: uuid.UUID,
    confirm_in: DocumentConfirmInput,
    current_user: User,
) -> SaleDetailResponse:
    """
    Finalizes a reviewed ScannedDocument by validating all financial & duplicate rules,
    optionally creating a new customer if explicitly chosen, invoking the existing
    `sales_service.create_sale` workflow, and attaching the ScannedDocument to the Sale.
    Strictly prevents double-submission.
    """
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=True)

    # Idempotent double-submission guard
    if doc.sale_id is not None:
        if confirm_in.idempotency_key and doc.confirm_idempotency_key == confirm_in.idempotency_key:
            return get_sale_by_id(db, doc.sale_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This scanned document has already been confirmed into Sale {doc.sale.sale_number if doc.sale else doc.sale_id}.",
        )

    state = confirm_in.reviewed_data
    state.suggested_customers = match_customers_for_extraction(db, state)
    match_products_for_extraction(db, state)
    val_summary = validate_extraction_state(db, doc, state)

    # Persist latest reviewed state & validation before checking blocks
    doc.reviewed_data = state.model_dump(mode="json")
    doc.validation_summary = val_summary.model_dump(mode="json")
    db.flush()

    if len(val_summary.blocking_reasons) > 0:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot confirm sale yet: " + " ".join(val_summary.blocking_reasons),
        )

    if val_summary.has_unacknowledged_discrepancy:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Financial discrepancies exist between extracted and calculated totals. Please resolve the figures or explicitly acknowledge the discrepancy before confirming.",
        )

    if val_summary.has_unacknowledged_duplicates:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Possible duplicate sales records were detected. Please inspect the existing record(s) or explicitly confirm that this is not a duplicate.",
        )

    # 1. Resolve Customer (Existing, Walk-In, or Explicitly Created New Customer — never auto-merged!)
    customer_id: Optional[uuid.UUID] = None
    clean_tin = re.sub(r"[\s\-]", "", str(state.customer_info.tin_number.value or "").strip())

    if state.is_walk_in:
        customer_id = None
    elif state.selected_customer_id:
        customer_id = state.selected_customer_id
    elif state.create_new_customer:
        new_cust_payload = CustomerCreate(
            name=str(state.customer_info.name.value or "").strip(),
            company_name=str(state.customer_info.company_name.value or "").strip() or None,
            tin_number=clean_tin or None,
            phone=str(state.customer_info.phone.value or "").strip() or None,
            address=str(state.customer_info.address.value or "").strip() or None,
            notes="Created from verified scanned document",
            confirm_duplicate=True,
        )
        created_cust = create_customer(db=db, customer_in=new_cust_payload, current_user=current_user)
        customer_id = created_cust.id

    # 2. Build SaleItemCreate list (incorporating any per-line discount into unit or sale discount cleanly)
    sale_items_in: List[SaleItemCreate] = []
    accumulated_line_discounts = Decimal("0.00")
    for line in state.items:
        qty_dec = _safe_decimal(line.quantity.value) or Decimal("0")
        price_dec = _safe_decimal(line.unit_price.value) or Decimal("0.00")
        line_disc = _safe_decimal(line.discount.value) or Decimal("0.00")
        accumulated_line_discounts += round_currency(max(Decimal("0.00"), line_disc))

        unit_str = str(line.unit.value or "pcs").strip().lower() or "pcs"
        desc_str = str(line.description.value or "").strip()

        sale_items_in.append(
            SaleItemCreate(
                product_id=line.matched_product_id,
                product_name=desc_str,
                description=desc_str,
                unit=unit_str[:30],
                quantity=qty_dec,
                unit_price=round_currency(price_dec),
            )
        )

    sale_disc = round_currency(
        (_safe_decimal(state.financial_info.discount.value) or Decimal("0.00"))
        + accumulated_line_discounts
    )

    # 3. Payment input ONLY if explicitly confirmed by employee
    payment_input: Optional[SalePaymentInput] = None
    if state.record_payment_confirmed and state.payment_method_selected != "credit":
        paid_amt = round_currency(_safe_decimal(state.financial_info.amount_paid.value) or Decimal("0.00"))
        if paid_amt > Decimal("0.00"):
            payment_input = SalePaymentInput(
                amount=paid_amt,
                payment_method=state.payment_method_selected,
                reference=(state.payment_reference or "").strip() or None,
                idempotency_key=f"doc-pmt-{doc.id}",
            )

    notes_parts: List[str] = []
    if state.notes and state.notes.strip():
        notes_parts.append(state.notes.strip())
    if state.discrepancy_acknowledgment_note and state.discrepancy_acknowledgment_note.strip():
        notes_parts.append(f"[OCR Review Note: {state.discrepancy_acknowledgment_note.strip()}]")

    idem_key = confirm_in.idempotency_key or f"doc-sale-{doc.id}"

    sale_payload = SaleCreate(
        customer_id=customer_id,
        fs_number=str(state.document_info.fs_number.value or "").strip(),
        paper_receipt_number=str(state.document_info.paper_receipt_number.value or "").strip() or None,
        buyer_tin=clean_tin,
        discount=sale_disc,
        vat_rate=Decimal("0.15"),
        notes=" | ".join(notes_parts) if notes_parts else None,
        items=sale_items_in,
        initial_payment=payment_input,
        idempotency_key=idem_key,
    )

    # 4. Delegate to existing sales_service.create_sale so all business controls,
    # sequential DL-YYYY-XXXX numbering, VAT-inclusive math, and audit logs apply!
    created_sale = create_sale(db=db, sale_in=sale_payload, current_user=current_user)

    # 5. Attach ScannedDocument to created Sale
    doc = _load_document_or_404(db, document_id)
    doc.sale_id = created_sale.id
    doc.status = "saved"
    doc.is_draft = False
    doc.confirmed_by = current_user.id
    doc.confirmed_at = datetime.now(timezone.utc)
    doc.confirm_idempotency_key = idem_key

    log_audit(
        db=db,
        action="DOCUMENT_CONFIRMED_TO_SALE",
        entity_type="ScannedDocument",
        entity_id=str(doc.id),
        user_id=current_user.id,
        new_value={
            "sale_id": str(created_sale.id),
            "sale_number": created_sale.sale_number,
            "grand_total": str(created_sale.grand_total),
        },
        reason=f"Confirmed scanned document into Sale {created_sale.sale_number}",
    )
    db.commit()

    return get_sale_by_id(db, created_sale.id)


def list_scanned_documents(
    db: Session,
    current_user: User,
    status_filter: Optional[str] = None,
    drafts_only: bool = False,
    page: int = 1,
    page_size: int = 15,
) -> ScannedDocumentListResponse:
    query = (
        select(ScannedDocument)
        .where(ScannedDocument.is_deleted.is_(False))
        .options(
            joinedload(ScannedDocument.uploader),
            joinedload(ScannedDocument.sale),
        )
    )

    # Enforce RBAC: sales employees only list their own scanned documents
    if current_user.role != "admin":
        query = query.where(ScannedDocument.uploaded_by == current_user.id)

    if status_filter:
        query = query.where(ScannedDocument.status == status_filter)
    if drafts_only:
        query = query.where(ScannedDocument.is_draft.is_(True))

    count_stmt = select(func.count()).select_from(query.subquery())
    total = db.scalar(count_stmt) or 0
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.scalars(
            query.order_by(desc(ScannedDocument.updated_at))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    items: List[ScannedDocumentSummaryResponse] = []
    for d in rows:
        active = d.reviewed_data or d.extracted_data or {}
        fs_val = (
            ((active.get("document_info") or {}).get("fs_number") or {}).get("value")
            if isinstance(active, dict)
            else None
        )
        cust_val = (
            ((active.get("customer_info") or {}).get("name") or {}).get("value")
            if isinstance(active, dict)
            else None
        )
        gt_val = (
            (d.validation_summary or {}).get("calculated_grand_total")
            if isinstance(d.validation_summary, dict)
            else None
        )
        items.append(
            ScannedDocumentSummaryResponse(
                id=d.id,
                status=d.status,  # type: ignore
                is_draft=d.is_draft,
                ocr_provider=d.ocr_provider,
                document_type_detected=d.document_type_detected,
                page_count=d.page_count,
                total_size_bytes=d.total_size_bytes,
                fs_number=str(fs_val) if fs_val else None,
                customer_name=str(cust_val) if cust_val else None,
                grand_total=str(gt_val) if gt_val is not None else None,
                sale_id=d.sale_id,
                sale_number=d.sale.sale_number if d.sale else None,
                uploaded_by=d.uploaded_by,
                uploaded_by_name=d.uploader.full_name if d.uploader else "Unknown",
                error_message=d.error_message,
                created_at=d.created_at,
                updated_at=d.updated_at,
            )
        )

    return ScannedDocumentListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def delete_unfinalized_document(
    db: Session,
    document_id: uuid.UUID,
    current_user: User,
) -> dict:
    """
    Deletes an unfinalized uploaded/draft/failed ScannedDocument and purges its raw files.
    Strictly blocks deletion of any document attached to a finalized Sale record (even for Administrators).
    """
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=True)

    if doc.sale_id is not None or doc.status == "saved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete a document attached to a finalized financial transaction. Finalized sale attachments and audit history must be retained.",
        )

    keys_to_delete: List[str] = []
    for p in doc.pages:
        keys_to_delete.append(p.storage_key)
        keys_to_delete.append(p.preview_storage_key)

    doc.is_deleted = True
    doc.deleted_at = datetime.now(timezone.utc)
    doc.deleted_by = current_user.id
    doc.raw_ocr_payload = None

    log_audit(
        db=db,
        action="DOCUMENT_DELETE_UNFINALIZED",
        entity_type="ScannedDocument",
        entity_id=str(doc.id),
        user_id=current_user.id,
        old_value={"status": doc.status, "page_count": doc.page_count},
        reason="Removed unfinalized scanned document",
    )
    db.commit()

    for key in keys_to_delete:
        delete_stored_file_quietly(key)

    return {"message": "Unfinalized scanned document removed."}


def purge_expired_unfinalized_documents(db: Session, admin_user: User) -> dict:
    """
    Administrator retention action: purges abandoned/failed unfinalized documents older than
    `unfinalized_retention_days`. Finalized sale attachments (`sale_id IS NOT NULL`) are never touched.
    """
    cfg = get_or_create_scan_settings(db)
    cutoff = datetime.now(timezone.utc) - timedelta(days=cfg.unfinalized_retention_days)

    expired_docs = list(
        db.scalars(
            select(ScannedDocument)
            .where(
                ScannedDocument.is_deleted.is_(False),
                ScannedDocument.sale_id.is_(None),
                ScannedDocument.status != "saved",
                ScannedDocument.updated_at < cutoff,
            )
            .options(selectinload(ScannedDocument.pages))
        ).all()
    )

    purged_count = 0
    keys_to_delete: List[str] = []
    for d in expired_docs:
        for p in d.pages:
            keys_to_delete.append(p.storage_key)
            keys_to_delete.append(p.preview_storage_key)
        d.is_deleted = True
        d.deleted_at = datetime.now(timezone.utc)
        d.deleted_by = admin_user.id
        d.raw_ocr_payload = None
        purged_count += 1

    log_audit(
        db=db,
        action="DOCUMENT_RETENTION_PURGE",
        entity_type="ScannedDocument",
        entity_id="bulk",
        user_id=admin_user.id,
        new_value={
            "purged_count": purged_count,
            "retention_days": cfg.unfinalized_retention_days,
        },
        reason="Administrator executed unfinalized document retention cleanup",
    )
    db.commit()

    for k in keys_to_delete:
        delete_stored_file_quietly(k)

    return {
        "purged_count": purged_count,
        "retention_days": cfg.unfinalized_retention_days,
        "message": f"Purged {purged_count} expired unfinalized document(s). All finalized sale documents remain intact.",
    }


def get_authorized_page_file(
    db: Session,
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    current_user: User,
    preview: bool = True,
) -> Tuple[str, str, str]:
    """
    Verifies RBAC permissions and returns (absolute_file_path, mime_type, download_filename)
    without ever exposing internal disk paths in API responses.
    """
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=False)

    page = next((p for p in doc.pages if p.id == page_id), None)
    if not page:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document page not found",
        )

    key = page.preview_storage_key if preview else page.storage_key
    fallback = page.preview_bytes if preview else page.original_bytes
    mime = "image/png" if preview else page.mime_type
    fname = f"page_{page.page_number}_preview.png" if preview else page.original_filename
    path = ensure_file_cached(key, fallback)
    return path, mime, fname
