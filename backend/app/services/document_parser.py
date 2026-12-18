import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Optional, Tuple

from backend.app.schemas.document_scan import (
    BoundingBox,
    DocumentExtractionState,
    ExtractedCustomerInfo,
    ExtractedDocumentInfo,
    ExtractedField,
    ExtractedFinancialInfo,
    ExtractedProductLine,
    FieldConfidenceStatus,
)
from backend.app.services.ocr_provider import OCRPageResult, OCRRegion

# Known Delgone Trading PLC seller identifiers (must not be confused with customer TIN/phone)
SELLER_TINS = {"0000048371"}
SELLER_PHONES = {"0115150122", "251115150122", "+251115150122"}

KNOWN_UNITS = {
    "pcs",
    "pc",
    "piece",
    "pieces",
    "pack",
    "pkt",
    "box",
    "bx",
    "roll",
    "rolls",
    "ream",
    "reams",
    "rm",
    "set",
    "sets",
    "can",
    "cans",
    "kg",
    "g",
    "ltr",
    "liter",
    "sheet",
    "sheets",
    "pad",
    "pads",
    "doz",
    "dozen",
    "m",
    "sqm",
}

ALL_LABEL_PATTERNS = re.compile(
    r"^(bill\s*to|customer(\s*name)?|buyer(\s*name)?|client|company(\s*name)?|organization|"
    r"tin(\s*no\.?|\s*number)?|buyer'?s?\s*tin|vat\s*reg(\.\s*no)?|"
    r"address|location|city|"
    r"tel\.?|telephone|phone(\s*no\.?)?|mobile|mob\.?|"
    r"date(\s*&\s*time)?|invoice\s*date|sale\s*date|"
    r"reference|ref(\.|\s*no\.?)?|invoice(\s*no\.?|\s*#)?|inv\.?\s*no\.?|"
    r"receipt(\s*no\.?|\s*#)?|paper\s*receipt(\s*no\.?)?|voucher(\s*no\.?)?|"
    r"fs\s*no\.?|fsno\.?|fs\s*#|fiscal\s*no\.?|"
    r"station|store|branch|cashier|prepared\s*by|"
    r"payment\s*method|payment\s*mode|amount\s*in\s*words|"
    r"sub\s*-?\s*total|taxable(\s*amount)?|txbl\d*|"
    r"discount|less\s*discount|"
    r"vat(\s*\(?\d+%?\)?)?|tax\d*(\s*15%?)?|"
    r"grand\s*total|total(\s*amount)?|net\s*amount|"
    r"amount\s*paid|paid(\s*amount)?|cash\s*received|"
    r"balance(\s*due)?|outstanding(\s*balance)?|remaining(\s*balance)?)\s*[:.\-]?\s*$",
    re.IGNORECASE,
)

WATERMARK_WORDS = {"attachment", "copy", "duplicate", "original", "draft"}


def _region_to_bbox(region: OCRRegion) -> BoundingBox:
    return BoundingBox(
        page_number=region.page_number,
        x=max(0.0, min(1.0, region.x)),
        y=max(0.0, min(1.0, region.y)),
        width=max(0.0, min(1.0 - region.x, region.width)),
        height=max(0.0, min(1.0 - region.y, region.height)),
    )


def _merge_bboxes(regions: List[OCRRegion]) -> Optional[BoundingBox]:
    if not regions:
        return None
    page = regions[0].page_number
    same_page = [r for r in regions if r.page_number == page]
    min_x = max(0.0, min(r.x for r in same_page))
    min_y = max(0.0, min(r.y for r in same_page))
    max_x = min(1.0, max(r.x + r.width for r in same_page))
    max_y = min(1.0, max(r.y + r.height for r in same_page))
    return BoundingBox(
        page_number=page,
        x=round(min_x, 4),
        y=round(min_y, 4),
        width=round(max(0.005, max_x - min_x), 4),
        height=round(max(0.005, max_y - min_y), 4),
    )


def _classify_confidence(
    conf: Optional[float],
    high_threshold: float = 0.85,
    low_threshold: float = 0.60,
    is_valid: bool = True,
    is_unreadable: bool = False,
) -> FieldConfidenceStatus:
    if is_unreadable:
        return "unreadable"
    if not is_valid:
        return "invalid"
    if conf is None:
        return "missing"
    if conf < low_threshold:
        return "low"
    if conf < high_threshold:
        return "low"
    return "high"


def _make_field(
    value: Optional[object],
    raw_text: Optional[str],
    regions: List[OCRRegion],
    high_threshold: float = 0.85,
    low_threshold: float = 0.60,
    is_valid: bool = True,
    is_unreadable: bool = False,
    notes: Optional[str] = None,
) -> ExtractedField:
    if value is None and not raw_text:
        return ExtractedField(status="missing")
    avg_conf = (
        round(sum(r.confidence for r in regions) / len(regions), 4)
        if regions
        else None
    )
    status = _classify_confidence(
        avg_conf,
        high_threshold=high_threshold,
        low_threshold=low_threshold,
        is_valid=is_valid,
        is_unreadable=is_unreadable,
    )
    return ExtractedField(
        value=value,
        raw_text=raw_text,
        confidence=avg_conf,
        status=status,
        bbox=_merge_bboxes(regions),
        notes=notes,
    )


def parse_monetary_string(raw: str) -> Tuple[Optional[Decimal], bool]:
    """
    Parses a monetary or quantity string safely into Decimal without inventing digits.
    Handles:
      - Standard thousands commas: '1,566.00' -> Decimal('1566.00')
      - Watermark/OCR comma-as-decimal: '8,70' -> Decimal('8.70')
      - Currency prefixes/suffixes: 'ETB 1,800.90', 'Birr 250.00'
    Returns (decimal_value, is_unreadable_or_ambiguous).
    """
    if not raw or not raw.strip():
        return None, False

    cleaned = raw.strip()
    cleaned = re.sub(r"(?i)\b(etb|birr|br\.?)\b", "", cleaned).strip()
    cleaned = cleaned.replace(" ", "")

    # Strip leading '+' or trailing '*' (common on Ethiopian ETR slips e.g. *1,800.90*)
    cleaned = cleaned.strip("+*")

    # Detect unreadable OCR substitutions inside numbers (e.g., '1,8O0.?0', '8.?0')
    if re.search(r"[?]", cleaned):
        return None, True
    # If mixed letters and digits where it looks like a corrupted number
    if re.search(r"\d", cleaned) and re.search(r"[A-Za-z]", cleaned):
        return None, True

    # Case 1: Comma used as decimal separator (e.g. '8,70' or '125,50' — no dot, ends with ,dd)
    if "." not in cleaned and re.match(r"^-?\d+,\d{2}$", cleaned):
        cleaned = cleaned.replace(",", ".")
    else:
        # Standard thousands commas: validate comma grouping if commas exist
        cleaned = cleaned.replace(",", "")

    if not re.match(r"^-?\d+(\.\d+)?$", cleaned):
        return None, True

    try:
        dec = Decimal(cleaned)
        return dec, False
    except InvalidOperation:
        return None, True


def _humanize_joined_words(text: str) -> str:
    """Restores space in CamelCase OCR tokens like 'WolduAbreha' -> 'Woldu Abreha' or 'RING10MM' -> 'RING 10MM'."""
    if not text:
        return text
    # CamelCase person/company names
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    # Word followed by digits in uppercase descriptions like RING10MM -> RING 10MM (skip codes with hyphens like CSI-ST1-01)
    if "-" not in spaced and "/" not in spaced:
        spaced = re.sub(r"^([A-Z]{3,})(\d)", r"\1 \2", spaced)
    return re.sub(r"\s+", " ", spaced).strip()


def _parse_date_string(raw: str) -> Tuple[Optional[str], bool]:
    """
    Normalizes common Ethiopian/international invoice date strings to YYYY-MM-DD (or ISO datetime).
    Handles joined OCR timestamps like '11/19/202611:24:46'.
    """
    if not raw or not raw.strip():
        return None, False
    txt = raw.strip()
    # Fix joined YYYYHH:MM:SS e.g. '11/19/202611:24:46' -> '11/19/2026 11:24:46'
    txt = re.sub(r"(\d{4})(\d{2}:\d{2}(:\d{2})?)", r"\1 \2", txt)

    date_part_match = re.search(
        r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})",
        txt,
    )
    candidate = date_part_match.group(1) if date_part_match else txt

    formats = [
        "%m/%d/%Y",
        "%d/%m/%Y",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d-%m-%Y",
        "%m-%d-%Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%d/%m/%y",
        "%m/%d/%y",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(candidate, fmt)
            if 2000 <= dt.year <= 2100:
                return dt.strftime("%Y-%m-%d"), True
        except ValueError:
            continue

    return raw.strip(), False


def _group_regions_into_rows(
    regions: List[OCRRegion], y_tolerance: float = 0.016
) -> List[List[OCRRegion]]:
    """Groups OCR regions on the same page into visual horizontal rows sorted left-to-right."""
    if not regions:
        return []
    sorted_by_y = sorted(regions, key=lambda r: (r.page_number, r.y + r.height * 0.5, r.x))
    rows: List[List[OCRRegion]] = []

    for reg in sorted_by_y:
        # Filter out isolated giant diagonal watermark words
        if reg.text.strip().lower() in WATERMARK_WORDS and reg.height > 0.08:
            continue
        reg_cy = reg.y + reg.height * 0.5
        placed = False
        for row in reversed(rows[-4:]):
            if row[0].page_number != reg.page_number:
                continue
            row_cy = sum(r.y + r.height * 0.5 for r in row) / len(row)
            tol = max(y_tolerance, min(reg.height, row[0].height) * 0.55)
            if abs(reg_cy - row_cy) <= tol:
                row.append(reg)
                row.sort(key=lambda r: r.x)
                placed = True
                break
        if not placed:
            rows.append([reg])

    return rows


def _is_label_token(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    return bool(ALL_LABEL_PATTERNS.match(t))


def _is_seller_header_region(region: OCRRegion, all_page_regions: List[OCRRegion]) -> bool:
    """
    Identifies whether a region belongs to Delgone Trading PLC's own company masthead
    at the top of an invoice (above the document title / Bill To block).
    """
    if region.page_number != 1:
        return False
    # Find y of 'Bill to' or 'Cash Sales Attachment' or 'Customer'
    cutoff_y = 0.19
    for r in all_page_regions:
        low = r.text.strip().lower()
        if any(
            anchor in low
            for anchor in (
                "cash sales attachment",
                "credit sales attachment",
                "billto",
                "bill to",
                "buyer",
                "customer",
            )
        ):
            cutoff_y = min(cutoff_y, r.y + 0.01)
    return region.y < cutoff_y


def parse_ocr_pages_to_extraction(
    page_results: List[OCRPageResult],
    high_threshold: float = 0.85,
    low_threshold: float = 0.60,
) -> DocumentExtractionState:
    """
    Converts multi-page OCR regions into a structured DocumentExtractionState.
    Never invents missing values; preserves bounding boxes and per-field confidence statuses.
    """
    doc_info = ExtractedDocumentInfo()
    cust_info = ExtractedCustomerInfo()
    fin_info = ExtractedFinancialInfo()
    items: List[ExtractedProductLine] = []

    all_regions: List[OCRRegion] = []
    for pr in page_results:
        all_regions.extend(pr.regions)

    if not all_regions:
        return DocumentExtractionState(
            document_info=doc_info,
            customer_info=cust_info,
            items=[],
            financial_info=fin_info,
        )

    page1_regions = [r for r in all_regions if r.page_number == 1]

    # 1. Detect Document Type
    for reg in all_regions:
        low = reg.text.strip().lower()
        for dtype_phrase, canonical in (
            ("cash sales attachment", "Cash Sales Attachment"),
            ("credit sales attachment", "Credit Sales Attachment"),
            ("cash sales invoice", "Cash Sales Invoice"),
            ("credit sales invoice", "Credit Sales Invoice"),
            ("fiscal receipt", "Fiscal Receipt"),
            ("proforma invoice", "Proforma Invoice"),
            ("sales receipt", "Sales Receipt"),
            ("tax invoice", "Tax Invoice"),
            ("sales invoice", "Sales Invoice"),
        ):
            if dtype_phrase in low:
                doc_info.document_type = _make_field(
                    canonical, reg.text, [reg], high_threshold, low_threshold
                )
                break
        if doc_info.document_type.value:
            break

    rows = _group_regions_into_rows(all_regions)

    # Track table header position per page: {page_num: (header_y, column_map)}
    table_headers: Dict[int, Tuple[float, Dict[str, float]]] = {}
    table_end_y: Dict[int, float] = {}
    other_refs_parts: List[str] = []
    other_refs_regs: List[OCRRegion] = []

    # 2. Scan rows for metadata key-value pairs, table headers, and totals
    for row in rows:
        page_num = row[0].page_number
        row_y = sum(r.y for r in row) / len(row)
        row_joined_lower = " ".join(r.text.strip().lower() for r in row)

        # Detect Items Table Header row
        has_desc_col = any(
             any(k in r.text.lower() for k in ("description", "item", "particular", "product"))
            for r in row
        )
        has_price_or_qty_col = any(
            any(k in r.text.lower() for k in ("qty", "quantity", "unit price", "price", "line total", "amount"))
            for r in row
        )
        if has_desc_col and has_price_or_qty_col and page_num not in table_headers:
            col_map: Dict[str, float] = {}
            for r in row:
                rl = r.text.strip().lower()
                cx = r.x + r.width * 0.5
                if rl in ("id", "no", "no.", "s.n", "sn", "#", "code"):
                    col_map["id"] = cx
                elif any(k in rl for k in ("description", "particular", "product", "item")):
                    col_map["description"] = r.x
                elif rl in ("unit", "uom"):
                    col_map["unit"] = cx
                elif any(k in rl for k in ("quantity", "qty")):
                    col_map["quantity"] = cx
                elif "price" in rl or "rate" in rl:
                    col_map["unit_price"] = cx
                elif "discount" in rl or "disc" in rl:
                    col_map["discount"] = cx
                elif any(k in rl for k in ("line total", "total", "amount", "subtotal")):
                    col_map["line_total"] = cx
            table_headers[page_num] = (row_y + max(r.height for r in row), col_map)
            continue

        # Detect start of bottom financial summary / footer after table
        if page_num in table_headers and page_num not in table_end_y:
            if any(
                kw in row_joined_lower
                for kw in (
                    "subtotal",
                    "sub total",
                    "sub-total",
                    "grand total",
                    "amount in words",
                    "payment method",
                    "paymentmethod",
                    "txbl1",
                    "taxable",
                )
            ):
                table_end_y[page_num] = row_y - 0.005

        # Parse inline 'Label: Value' or adjacent cell '[Label] [Value]' inside row
        idx = 0
        while idx < len(row):
            reg = row[idx]
            txt = reg.text.strip()
            is_seller_hdr = _is_seller_header_region(reg, page1_regions)

            # Check inline patterns first (e.g. 'FS No: 00009067', 'TIN: 0004391542', 'TEL. 0115150122')
            inline_match = re.match(
                r"^(bill\s*to|customer(\s*name)?|buyer(\s*name)?|company(\s*name)?|"
                r"buyer'?s?\s*tin|tin\.?|tel\.?|phone(\s*no\.?)?|mobile|address|"
                r"date|reference|ref\.?\s*no\.?|invoice(\s*no\.?)?|paper\s*receipt(\s*no\.?)?|receipt(\s*no\.?)?|"
                r"fs\s*no\.?|fsno\.?|fs\s*#|station|store|"
                r"payment\s*method|amount\s*in\s*words|"
                r"sub\s*-?\s*total|discount|vat(\s*\(?\d+%?\)?)?|grand\s*total|total|"
                r"amount\s*paid|paid|balance(\s*due)?|outstanding(\s*balance)?)\s*[:.\-]\s*(.+)$",
                txt,
                re.IGNORECASE,
            )

            label_raw = None
            val_raw = None
            val_regs: List[OCRRegion] = []

            if inline_match and inline_match.group(9) is None:
                # Safe extraction using group(1) and last group
                pass

            if inline_match:
                label_raw = inline_match.group(1).strip().lower()
                val_raw = inline_match.groups()[-1].strip()
                val_regs = [reg]
            elif _is_label_token(txt) or txt.lower().replace(" ", "") in (
                "billto",
                "paymentmethod",
                "amountinwords",
                "fsno",
                "grandtotal",
                "subtotal",
                "amountpaid",
                "balancedue",
                "outstandingbalance",
                "paperreceipt",
            ):
                label_raw = txt.strip(" :.-").lower()
                # Look at immediate neighbor(s) to the right before the next label column
                # Left-column metadata cells stop before x=0.58 if label is at x < 0.30
                max_right_x = 0.59 if reg.x < 0.30 else 1.0
                collected_texts: List[str] = []
                j = idx + 1
                while j < len(row):
                    nxt = row[j]
                    if nxt.x >= max_right_x:
                        break
                    nxt_clean = nxt.text.strip()
                    if _is_label_token(nxt_clean) or nxt_clean.lower().replace(" ", "") in (
                        "date",
                        "reference",
                        "fsno",
                        "station",
                        "store",
                        "subtotal",
                        "vat",
                        "grandtotal",
                    ):
                        break
                    collected_texts.append(nxt_clean)
                    val_regs.append(nxt)
                    # For numeric totals on the right, take single cell
                    if label_raw in ("subtotal", "sub total", "vat", "grand total", "grandtotal", "discount", "total"):
                        break
                    j += 1
                if collected_texts:
                    val_raw = " ".join(collected_texts).strip()
                    idx = j - 1

            if label_raw and val_raw:
                norm_lbl = re.sub(r"[\s.\-:]+", "", label_raw)

                # Customer Name / Bill To
                if norm_lbl in ("billto", "customer", "customername", "buyer", "buyername", "client"):
                    if not cust_info.name.value and val_raw not in ("-", "_"):
                        human_name = _humanize_joined_words(val_raw)
                        cust_info.name = _make_field(
                            human_name, val_raw, val_regs, high_threshold, low_threshold
                        )

                # Company Name
                elif norm_lbl in ("company", "companyname", "organization"):
                    if not cust_info.company_name.value and val_raw not in ("-", "_"):
                        cust_info.company_name = _make_field(
                            _humanize_joined_words(val_raw),
                            val_raw,
                            val_regs,
                            high_threshold,
                            low_threshold,
                        )

                # Buyer TIN (skip Delgone's own seller TIN!)
                elif norm_lbl in ("tin", "tinno", "tinnumber", "buyerstin", "buyertin"):
                    digits_only = re.sub(r"[\s\-]", "", val_raw)
                    if not is_seller_hdr and digits_only not in SELLER_TINS:
                        is_valid_tin = bool(re.match(r"^\d{9,12}$", digits_only))
                        is_unread = bool(re.search(r"[?]", val_raw))
                        if not cust_info.tin_number.value or is_valid_tin:
                            cust_info.tin_number = _make_field(
                                digits_only if not is_unread else val_raw,
                                val_raw,
                                val_regs,
                                high_threshold,
                                low_threshold,
                                is_valid=is_valid_tin,
                                is_unreadable=is_unread,
                                notes=None
                                if is_valid_tin
                                else "TIN should be 9–12 digits (preserving leading zeros).",
                            )

                # Customer Phone (skip Delgone's own header phone!)
                elif norm_lbl in ("tel", "telephone", "phone", "phoneno", "mobile", "mob"):
                    clean_ph = re.sub(r"[\s\-()]", "", val_raw)
                    if not is_seller_hdr and clean_ph not in SELLER_PHONES:
                        cust_info.phone = _make_field(
                            val_raw.strip(), val_raw, val_regs, high_threshold, low_threshold
                        )

                # Customer Address (skip seller header)
                elif norm_lbl in ("address", "location", "city") and not is_seller_hdr:
                    if val_raw not in ("-", "_"):
                        cust_info.address = _make_field(
                            val_raw, val_raw, val_regs, high_threshold, low_threshold
                        )

                # Document Date
                elif norm_lbl in ("date", "date&time", "invoicedate", "saledate"):
                    parsed_dt, dt_ok = _parse_date_string(val_raw)
                    doc_info.document_date = _make_field(
                        parsed_dt,
                        val_raw,
                        val_regs,
                        high_threshold,
                        low_threshold,
                        is_valid=dt_ok,
                    )

                # FS Number (preserve exact leading zeros!)
                elif norm_lbl in ("fsno", "fs#", "fiscalno"):
                    clean_fs = val_raw.strip()
                    is_unread = bool(re.search(r"[?]", clean_fs))
                    doc_info.fs_number = _make_field(
                        clean_fs,
                        val_raw,
                        val_regs,
                        high_threshold,
                        low_threshold,
                        is_unreadable=is_unread,
                    )

                # Paper Receipt Number
                elif norm_lbl in ("paperreceipt", "paperreceiptno", "receipt", "receiptno", "receipt#", "voucher", "voucherno"):
                    doc_info.paper_receipt_number = _make_field(
                        val_raw.strip(), val_raw, val_regs, high_threshold, low_threshold
                    )

                # Invoice / Reference Number
                elif norm_lbl in ("reference", "ref", "refno", "invoice", "invoiceno", "invoice#", "invno"):
                    doc_info.invoice_number = _make_field(
                        val_raw.strip(), val_raw, val_regs, high_threshold, low_threshold
                    )
                    if not doc_info.paper_receipt_number.value:
                        doc_info.paper_receipt_number = _make_field(
                            val_raw.strip(), val_raw, val_regs, high_threshold, low_threshold
                        )

                # Station / Store / Other references
                elif norm_lbl in ("station", "store", "branch"):
                    other_refs_parts.append(f"{label_raw.title()}: {val_raw}")
                    other_refs_regs.extend(val_regs)

                # Payment Method
                elif norm_lbl in ("paymentmethod", "paymentmode"):
                    if val_raw not in ("-", "_"):
                        fin_info.payment_method = _make_field(
                            val_raw, val_raw, val_regs, high_threshold, low_threshold
                        )

                # Amount in Words
                elif norm_lbl == "amountinwords":
                    fin_info.amount_in_words = _make_field(
                        val_raw, val_raw, val_regs, high_threshold, low_threshold
                    )

                # Financial Totals: Subtotal
                elif norm_lbl in ("subtotal", "taxable", "taxableamount", "txbl1"):
                    dec, unread = parse_monetary_string(val_raw)
                    fin_info.subtotal = _make_field(
                        str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if dec is not None else None,
                        val_raw,
                        val_regs,
                        high_threshold,
                        low_threshold,
                        is_valid=dec is not None and dec >= 0,
                        is_unreadable=unread,
                    )

                # Discount
                elif norm_lbl in ("discount", "lessdiscount"):
                    dec, unread = parse_monetary_string(val_raw)
                    fin_info.discount = _make_field(
                        str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if dec is not None else None,
                        val_raw,
                        val_regs,
                        high_threshold,
                        low_threshold,
                        is_valid=dec is not None and dec >= 0,
                        is_unreadable=unread,
                    )

                # VAT Amount & Rate
                elif norm_lbl.startswith("vat") or norm_lbl.startswith("tax"):
                    # Check if explicit percentage rate was in label (e.g. 'VAT (15%)' or 'VAT 10%')
                    rate_m = re.search(r"(\d+(?:\.\d+)?)\s*%", txt)
                    if rate_m:
                        pct = Decimal(rate_m.group(1)) / Decimal("100")
                        fin_info.vat_rate = _make_field(
                            str(pct.quantize(Decimal("0.0001"))),
                            rate_m.group(0),
                            [reg],
                            high_threshold,
                            low_threshold,
                        )
                    dec, unread = parse_monetary_string(val_raw)
                    fin_info.vat_amount = _make_field(
                        str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if dec is not None else None,
                        val_raw,
                        val_regs,
                        high_threshold,
                        low_threshold,
                        is_valid=dec is not None and dec >= 0,
                        is_unreadable=unread,
                    )

                # Grand Total
                elif norm_lbl in ("grandtotal", "total", "totalamount", "netamount"):
                    # Avoid overwriting explicit Grand Total with an earlier table header word 'Total'
                    if norm_lbl == "grandtotal" or not fin_info.grand_total.value:
                        dec, unread = parse_monetary_string(val_raw)
                        if dec is not None or unread:
                            fin_info.grand_total = _make_field(
                                str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if dec is not None else None,
                                val_raw,
                                val_regs,
                                high_threshold,
                                low_threshold,
                                is_valid=dec is not None and dec >= 0,
                                is_unreadable=unread,
                            )

                # Amount Paid
                elif norm_lbl in ("amountpaid", "paid", "paidamount", "cashreceived"):
                    dec, unread = parse_monetary_string(val_raw)
                    if dec is not None or unread:
                        fin_info.amount_paid = _make_field(
                            str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if dec is not None else None,
                            val_raw,
                            val_regs,
                            high_threshold,
                            low_threshold,
                            is_valid=dec is not None and dec >= 0,
                            is_unreadable=unread,
                        )

                # Outstanding Balance
                elif norm_lbl in ("balance", "balancedue", "outstanding", "outstandingbalance", "remainingbalance"):
                    dec, unread = parse_monetary_string(val_raw)
                    if dec is not None or unread:
                        fin_info.outstanding_balance = _make_field(
                            str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if dec is not None else None,
                            val_raw,
                            val_regs,
                            high_threshold,
                            low_threshold,
                            is_valid=dec is not None and dec >= 0,
                            is_unreadable=unread,
                        )

            idx += 1

    # Fallback pattern scan for FS No. on ETR thermal receipts e.g. 'FS No. 00048912' anywhere in text
    if not doc_info.fs_number.value:
        for reg in all_regions:
            m = re.search(r"\bFS\s*(?:NO\.?|#)?\s*[:.\-]?\s*([A-Z0-9\-]{4,25})\b", reg.text, re.IGNORECASE)
            if m and m.group(1).lower() not in ("no", "number"):
                doc_info.fs_number = _make_field(
                    m.group(1).strip(), reg.text, [reg], high_threshold, low_threshold
                )
                break

    if other_refs_parts:
        doc_info.other_references = _make_field(
            " | ".join(other_refs_parts),
            " | ".join(other_refs_parts),
            other_refs_regs,
            high_threshold,
            low_threshold,
        )

    # 3. Extract Product Line Items from Table Rows (across all pages!)
    line_counter = 1
    for row in rows:
        page_num = row[0].page_number
        row_y = sum(r.y for r in row) / len(row)

        if page_num in table_headers:
            start_y, col_map = table_headers[page_num]
            end_y = table_end_y.get(page_num, 0.96)
            if row_y < start_y - 0.005 or row_y > end_y:
                continue
        else:
            # Heuristic fallback for ETR slips without formal table headers:
            # look for rows containing description + quantity + unit price + total
            if len(row) < 3:
                continue
            low_row = " ".join(r.text.lower() for r in row)
            if any(
                k in low_row
                for k in ("subtotal", "grand total", "vat", "tin", "fsno", "bill to", "amount in words", "delgone")
            ):
                continue

        parsed_line = _parse_product_table_row(
            row=row,
            line_index=line_counter,
            col_map=table_headers.get(page_num, (0.0, {}))[1],
            high_threshold=high_threshold,
            low_threshold=low_threshold,
        )
        if parsed_line is not None:
            items.append(parsed_line)
            line_counter += 1

    # 4. Infer VAT Rate & Detect VAT-Inclusive vs VAT-Exclusive Document Treatment
    _analyze_vat_treatment(fin_info, items, high_threshold, low_threshold)

    return DocumentExtractionState(
        document_info=doc_info,
        customer_info=cust_info,
        items=items,
        financial_info=fin_info,
    )


def _parse_product_table_row(
    row: List[OCRRegion],
    line_index: int,
    col_map: Dict[str, float],
    high_threshold: float,
    low_threshold: float,
) -> Optional[ExtractedProductLine]:
    """
    Parses a horizontal row of OCR tokens inside a product table into an ExtractedProductLine.
    Handles 6-column Delgone attachments (ID | Description | Unit | Quantity | Unit Price | Line Total),
    5-column invoices (Description | Unit | Qty | Price | Total), and space-merged text lines.
    """
    # Filter out watermark noise
    tokens = [r for r in row if r.text.strip().lower() not in WATERMARK_WORDS]
    if not tokens:
        return None

    # Expand single merged line if embedded PDF returned an entire row as one string
    if len(tokens) == 1 and len(tokens[0].text.split()) >= 4:
        return _parse_single_string_item_row(
            tokens[0], line_index, high_threshold, low_threshold
        )

    item_code: Optional[str] = None
    desc_regs: List[OCRRegion] = []
    unit_reg: Optional[OCRRegion] = None
    numeric_cells: List[Tuple[OCRRegion, Optional[Decimal], bool]] = []

    for idx, reg in enumerate(tokens):
        txt = reg.text.strip()
        if not txt:
            continue

        # Leftmost short integer ID column (e.g. '373', '388', '1', '01')
        if idx == 0 and reg.x < 0.12 and re.match(r"^\d{1,5}\.?$", txt):
            item_code = txt.rstrip(".")
            continue

        # Unit column match
        if txt.lower().rstrip(".") in KNOWN_UNITS and unit_reg is None and reg.x > 0.25:
            unit_reg = reg
            continue

        # Right-side numeric columns (Qty, Unit Price, Discount, Line Total)
        dec, unread = parse_monetary_string(txt)
        if (dec is not None or unread) and (reg.x > 0.42 or len(desc_regs) > 0):
            numeric_cells.append((reg, dec, unread))
            continue

        desc_regs.append(reg)

    if not desc_regs and not numeric_cells:
        return None
    # Require at least a description and at least one numeric field (or >=2 numeric fields)
    if not desc_regs or len(numeric_cells) == 0:
        return None

    raw_desc = " ".join(r.text.strip() for r in desc_regs).strip()
    if not raw_desc or _is_label_token(raw_desc):
        return None
    human_desc = _humanize_joined_words(raw_desc)

    desc_field = _make_field(
        human_desc, raw_desc, desc_regs, high_threshold, low_threshold
    )

    unit_val = unit_reg.text.strip().lower().rstrip(".") if unit_reg else "pcs"
    unit_field = (
        _make_field(unit_val, unit_reg.text.strip(), [unit_reg], high_threshold, low_threshold)
        if unit_reg
        else ExtractedField(value="pcs", raw_text=None, confidence=None, status="missing")
    )

    qty_field = ExtractedField(status="missing")
    price_field = ExtractedField(status="missing")
    disc_field = ExtractedField(status="missing")
    total_field = ExtractedField(status="missing")

    def _num_to_field(cell: Tuple[OCRRegion, Optional[Decimal], bool], places: str = "0.01") -> ExtractedField:
        r_obj, d_val, unread_flag = cell
        formatted = (
            str(d_val.quantize(Decimal(places), rounding=ROUND_HALF_UP))
            if d_val is not None
            else None
        )
        # Strip trailing .000 on integer quantities for clean UI display while preserving exact decimals
        if places == "0.001" and d_val is not None:
            formatted = str(d_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if d_val == d_val.quantize(Decimal("0.01")) else formatted
        return _make_field(
            formatted,
            r_obj.text.strip(),
            [r_obj],
            high_threshold,
            low_threshold,
            is_valid=d_val is not None and d_val >= 0,
            is_unreadable=unread_flag,
        )

    if len(numeric_cells) >= 4:
        qty_field = _num_to_field(numeric_cells[0], "0.001")
        price_field = _num_to_field(numeric_cells[1], "0.01")
        disc_field = _num_to_field(numeric_cells[2], "0.01")
        total_field = _num_to_field(numeric_cells[-1], "0.01")
    elif len(numeric_cells) == 3:
        qty_field = _num_to_field(numeric_cells[0], "0.001")
        price_field = _num_to_field(numeric_cells[1], "0.01")
        total_field = _num_to_field(numeric_cells[2], "0.01")
    elif len(numeric_cells) == 2:
        # Usually Qty and Unit Price (or Unit Price and Line Total if Qty=1)
        qty_field = _num_to_field(numeric_cells[0], "0.001")
        price_field = _num_to_field(numeric_cells[1], "0.01")
    elif len(numeric_cells) == 1:
        total_field = _num_to_field(numeric_cells[0], "0.01")

    return ExtractedProductLine(
        line_index=line_index,
        item_code=item_code,
        description=desc_field,
        original_extracted_description=human_desc,
        quantity=qty_field,
        unit=unit_field,
        unit_price=price_field,
        line_total=total_field,
        discount=disc_field,
        bbox=_merge_bboxes(tokens),
    )


def _parse_single_string_item_row(
    reg: OCRRegion,
    line_index: int,
    high_threshold: float,
    low_threshold: float,
) -> Optional[ExtractedProductLine]:
    """Parses a space-delimited single-string PDF table row like '373 RING 10MM PCS 100.00 8.70 870.00'."""
    txt = reg.text.strip()
    m = re.match(
        r"^(?:(\d{1,5})\s+)?(.+?)\s+([A-Za-z]{1,10})\s+([\d,.?]+)\s+([\d,.?]+)\s+([\d,.?]+)$",
        txt,
    )
    if not m:
        return None
    code, desc_raw, unit_raw, qty_raw, price_raw, tot_raw = m.groups()
    if _is_label_token(desc_raw):
        return None
    q_dec, q_unr = parse_monetary_string(qty_raw)
    p_dec, p_unr = parse_monetary_string(price_raw)
    t_dec, t_unr = parse_monetary_string(tot_raw)
    if q_dec is None and p_dec is None and t_dec is None and not (q_unr or p_unr or t_unr):
        return None

    return ExtractedProductLine(
        line_index=line_index,
        item_code=code,
        description=_make_field(desc_raw.strip(), desc_raw, [reg], high_threshold, low_threshold),
        original_extracted_description=desc_raw.strip(),
        unit=_make_field(unit_raw.lower(), unit_raw, [reg], high_threshold, low_threshold),
        quantity=_make_field(
            str(q_dec) if q_dec is not None else None,
            qty_raw,
            [reg],
            high_threshold,
            low_threshold,
            is_valid=q_dec is not None and q_dec > 0,
            is_unreadable=q_unr,
        ),
        unit_price=_make_field(
            str(p_dec.quantize(Decimal("0.01"))) if p_dec is not None else None,
            price_raw,
            [reg],
            high_threshold,
            low_threshold,
            is_valid=p_dec is not None and p_dec >= 0,
            is_unreadable=p_unr,
        ),
        line_total=_make_field(
            str(t_dec.quantize(Decimal("0.01"))) if t_dec is not None else None,
            tot_raw,
            [reg],
            high_threshold,
            low_threshold,
            is_valid=t_dec is not None and t_dec >= 0,
            is_unreadable=t_unr,
        ),
        bbox=_region_to_bbox(reg),
    )


def _analyze_vat_treatment(
    fin_info: ExtractedFinancialInfo,
    items: List[ExtractedProductLine],
    high_threshold: float,
    low_threshold: float,
) -> None:
    """
    Checks stated Subtotal, VAT, and Grand Total relationships:
    - Infers VAT rate if VAT and Subtotal are present (e.g. 234.90 / 1566.00 = 0.1500).
    - Flags if stated VAT rate differs from 15% (0.15).
    - Flags if line item prices on the printed document are VAT-exclusive (sum of lines == Subtotal < Grand Total)
      so the employee can convert or acknowledge rather than silently miscalculating VAT!
    """
    try:
        sub = Decimal(str(fin_info.subtotal.value)) if fin_info.subtotal.value is not None else None
        vat = Decimal(str(fin_info.vat_amount.value)) if fin_info.vat_amount.value is not None else None
        gt = Decimal(str(fin_info.grand_total.value)) if fin_info.grand_total.value is not None else None
        disc = Decimal(str(fin_info.discount.value)) if fin_info.discount.value is not None else Decimal("0.00")
    except InvalidOperation:
        return

    if sub is not None and vat is not None and sub > Decimal("0.00") and not fin_info.vat_rate.value:
        net_base = sub - disc if (gt is not None and abs((sub - disc) + vat - gt) < abs(sub + vat - gt)) else sub
        if net_base > Decimal("0.00"):
            implied_rate = (vat / net_base).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            fin_info.vat_rate = ExtractedField(
                value=str(implied_rate),
                raw_text=f"{(implied_rate * 100).quantize(Decimal('0.01'))}%",
                confidence=fin_info.vat_amount.confidence,
                status="high" if abs(implied_rate - Decimal("0.15")) <= Decimal("0.002") else "low",
                bbox=fin_info.vat_amount.bbox,
            )

    # Check if VAT rate explicitly differs from standard 15%
    if fin_info.vat_rate.value is not None:
        try:
            r_dec = Decimal(str(fin_info.vat_rate.value))
            if abs(r_dec - Decimal("0.15")) > Decimal("0.003"):
                fin_info.vat_pricing_warning = (
                    f"Document indicates an effective VAT rate of {(r_dec * 100).quantize(Decimal('0.01'))}% "
                    f"instead of Delgone's standard 15% VAT rate. Please review carefully."
                )
        except InvalidOperation:
            pass

    # Check if document printed VAT-exclusive unit prices in table (sum(line_totals) == Subtotal < Grand Total)
    line_sum = Decimal("0.00")
    valid_lines = 0
    for it in items:
        if it.line_total.value is not None:
            try:
                line_sum += Decimal(str(it.line_total.value))
                valid_lines += 1
            except InvalidOperation:
                pass

    if (
        valid_lines > 0
        and sub is not None
        and gt is not None
        and vat is not None
        and vat > Decimal("0.00")
        and abs(line_sum - sub) <= Decimal("0.05")
        and abs((sub - disc) + vat - gt) <= Decimal("0.05")
        and gt > line_sum
    ):
        msg = (
            f"Printed table line prices sum to VAT-exclusive Subtotal ({sub:,.2f} ETB) with +{vat:,.2f} ETB VAT "
            f"added to reach Grand Total ({gt:,.2f} ETB). Because Delgone's ledger treats entered unit prices as "
            f"15% VAT-inclusive, convert line prices to VAT-inclusive (× 1.15) or review before confirming so Grand Total remains {gt:,.2f} ETB."
        )
        fin_info.vat_pricing_warning = (
            f"{fin_info.vat_pricing_warning} {msg}".strip()
            if fin_info.vat_pricing_warning
            else msg
        )
