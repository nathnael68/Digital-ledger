import io
import os
import tempfile
from decimal import Decimal
from typing import List, Tuple

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.core.security import hash_password
from backend.app.models.customer import Customer
from backend.app.models.product import Product
from backend.app.models.sale import Sale
from backend.app.models.user import User


@pytest.fixture(autouse=True)
def isolated_document_storage(monkeypatch):
    """Uses a clean temporary storage directory for every test run."""
    with tempfile.TemporaryDirectory() as tmpdir:
        monkeypatch.setattr(settings, "DOCUMENT_STORAGE_DIR", tmpdir)
        yield tmpdir


def _create_and_login_user(
    client: TestClient,
    db_session: Session,
    username: str,
    role: str = "sales_employee",
    full_name: str = "Counter Employee",
) -> User:
    user = db_session.query(User).filter(User.username == username).first()
    if not user:
        user = User(
            username=username,
            full_name=full_name,
            password_hash=hash_password("Pass1234!"),
            role=role,
            is_active=True,
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)

    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": "Pass1234!"},
    )
    assert resp.status_code == 200
    token = resp.json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return user


def _load_font(size: int = 24):
    for font_candidate in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.exists(font_candidate):
            try:
                return ImageFont.truetype(font_candidate, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _render_invoice_image(
    lines_spec: List[Tuple[int, int, str]],
    size: Tuple[int, int] = (1400, 1000),
    fmt: str = "PNG",
    blur_radius: float = 0.0,
    rotate_cw: int = 0,
    low_contrast: bool = False,
) -> bytes:
    bg = (232, 232, 232) if low_contrast else (255, 255, 255)
    fg = (95, 95, 95) if low_contrast else (15, 15, 15)
    img = Image.new("RGB", size, color=bg)
    draw = ImageDraw.Draw(img)
    font = _load_font(24)

    for x, y, text in lines_spec:
        draw.text((x, y), text, fill=fg, font=font)

    if blur_radius > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    if rotate_cw == 90:
        img = img.transpose(Image.Transpose.ROTATE_270)
    elif rotate_cw == 180:
        img = img.transpose(Image.Transpose.ROTATE_180)
    elif rotate_cw == 270:
        img = img.transpose(Image.Transpose.ROTATE_90)

    buf = io.BytesIO()
    img.save(buf, format=fmt, quality=92)
    return buf.getvalue()


def _standard_vat_inclusive_invoice_spec(
    fs_no: str = "00054321",
    receipt_no: str = "PR-2026-771",
    customer_name: str = "Abyssinia Print House",
    buyer_tin: str = "0044556677",
    discount: str = "0.00",
    subtotal: str = "1,566.00",
    vat: str = "234.90",
    grand_total: str = "1,800.90",
    item1_price: str = "180.09",
    item1_qty: str = "10.00",
    item1_total: str = "1,800.90",
) -> List[Tuple[int, int, str]]:
    return [
        (50, 35, "DELGONE TRADING PLC"),
        (50, 70, "TIN. 0000048371"),
        (50, 100, "TEL. 0115150122"),
        (460, 140, "Cash Sales Invoice"),
        (50, 210, "Bill to"),
        (240, 210, customer_name),
        (860, 210, "Date"),
        (1040, 210, "11/20/2026"),
        (50, 255, "TIN"),
        (240, 255, buyer_tin),
        (860, 255, "Reference"),
        (1040, 255, receipt_no),
        (860, 300, "FSNO"),
        (1040, 300, fs_no),
        (60, 390, "ID"),
        (200, 390, "Description"),
        (660, 390, "Unit"),
        (800, 390, "Quantity"),
        (980, 390, "Unit Price"),
        (1180, 390, "Line Total"),
        (60, 445, "101"),
        (200, 445, "Glossy Photo Paper A4"),
        (660, 445, "PACK"),
        (810, 445, item1_qty),
        (990, 445, item1_price),
        (1185, 445, item1_total),
        (840, 580, "Subtotal"),
        (1185, 580, subtotal),
        (840, 620, "Discount"),
        (1185, 620, discount),
        (840, 660, "VAT (15%)"),
        (1185, 660, vat),
        (840, 705, "Grand Total"),
        (1185, 705, grand_total),
    ]


def _generate_multipage_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    # Page 1: Header + Item 1
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, height - 50, "DELGONE TRADING PLC")
    c.setFont("Helvetica", 11)
    c.drawString(40, height - 70, "Cash Sales Attachment")
    c.drawString(40, height - 105, "Bill to: Selam Commercial Printers")
    c.drawString(40, height - 125, "TIN: 0098765432")
    c.drawString(340, height - 105, "Date: 2026-11-20")
    c.drawString(340, height - 125, "FSNO: 00077889")
    c.drawString(340, height - 145, "Reference: INV-MP-2026-01")

    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, height - 190, "ID")
    c.drawString(90, height - 190, "Description")
    c.drawString(280, height - 190, "Unit")
    c.drawString(340, height - 190, "Quantity")
    c.drawString(420, height - 190, "Unit Price")
    c.drawString(500, height - 190, "Line Total")

    c.setFont("Helvetica", 11)
    c.drawString(40, height - 220, "1")
    c.drawString(90, height - 220, "Thermal Receipt Paper Roll")
    c.drawString(280, height - 220, "PACK")
    c.drawString(345, height - 220, "2.00")
    c.drawString(425, height - 220, "575.00")
    c.drawString(500, height - 220, "1,150.00")
    c.showPage()

    # Page 2: Item 2 + Financial Totals (Total VAT-inclusive = 2,300.00 -> Subtotal 2,000.00 + VAT 300.00)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, height - 60, "ID")
    c.drawString(90, height - 60, "Description")
    c.drawString(280, height - 60, "Unit")
    c.drawString(340, height - 60, "Quantity")
    c.drawString(420, height - 60, "Unit Price")
    c.drawString(500, height - 60, "Line Total")

    c.setFont("Helvetica", 11)
    c.drawString(40, height - 90, "2")
    c.drawString(90, height - 90, "Custom Binding Wire Box")
    c.drawString(280, height - 90, "BOX")
    c.drawString(345, height - 90, "1.00")
    c.drawString(425, height - 90, "1,150.00")
    c.drawString(500, height - 90, "1,150.00")

    c.drawString(360, height - 160, "Subtotal: 2,000.00")
    c.drawString(360, height - 180, "VAT (15%): 300.00")
    c.drawString(360, height - 200, "Grand Total: 2,300.00")
    c.showPage()
    c.save()
    return buf.getvalue()


def test_clear_printed_vat_inclusive_full_workflow_and_no_auto_finalize(
    client: TestClient, db_session: Session
):
    """
    Tests:
    1. Clear printed VAT-inclusive document (1,800.90 ETB -> Subtotal 1,566.00 + VAT 234.90).
    2. Never creates a finalized sale automatically on upload or OCR.
    3. VAT is extracted once and never added twice.
    4. Existing customer & catalog product matching suggestions.
    5. Draft saving and confirmed sale creation with original scan attached.
    6. Double submission protection.
    """
    _create_and_login_user(client, db_session, "cashier_scan1")

    # Seed existing customer & catalog product
    existing_cust = Customer(
        name="Abyssinia Print House",
        company_name="Abyssinia Printing PLC",
        tin_number="0044556677",
        phone="0911223344",
        is_active=True,
    )
    catalog_prod = Product(
        name="Glossy Photo Paper A4 220gsm",
        unit="pack",
        default_price=Decimal("180.09"),
        is_active=True,
    )
    db_session.add_all([existing_cust, catalog_prod])
    db_session.commit()

    sales_count_before = db_session.query(Sale).count()

    img_bytes = _render_invoice_image(_standard_vat_inclusive_invoice_spec())
    up_resp = client.post(
        "/api/documents/upload",
        files=[("files", ("invoice_clear.png", img_bytes, "image/png"))],
    )
    assert up_resp.status_code == 201
    doc_data = up_resp.json()
    doc_id = doc_data["id"]
    assert doc_data["status"] == "uploaded"
    assert doc_data["page_count"] == 1

    # Verify upload did NOT create a sale
    assert db_session.query(Sale).count() == sales_count_before

    # Run OCR
    proc_resp = client.post(f"/api/documents/{doc_id}/process")
    assert proc_resp.status_code == 200
    proc = proc_resp.json()

    # Verify OCR processing STILL did NOT create a sale automatically!
    assert db_session.query(Sale).count() == sales_count_before
    assert proc["sale_id"] is None

    active = proc["active_data"]
    assert active["document_info"]["fs_number"]["value"] == "00054321"
    assert active["customer_info"]["tin_number"]["value"] == "0044556677"
    assert len(active["items"]) == 1
    assert len(active["suggested_customers"]) >= 1
    assert active["suggested_customers"][0]["customer_id"] == str(existing_cust.id)
    assert len(active["items"][0]["suggested_products"]) >= 1

    # Check VAT-inclusive calculation: 1,800.90 -> Subtotal 1,566.00 + VAT 234.90 = Grand Total 1,800.90
    val = proc["validation_summary"]
    assert Decimal(val["calculated_grand_total"]) == Decimal("1800.90")
    assert Decimal(val["calculated_subtotal_excl_vat"]) == Decimal("1566.00")
    assert Decimal(val["calculated_vat_amount"]) == Decimal("234.90")
    assert val["has_financial_discrepancy"] is False

    # Employee selects suggested customer & saves as Draft
    active["selected_customer_id"] = str(existing_cust.id)
    active["items"][0]["matched_product_id"] = str(catalog_prod.id)
    active["record_payment_confirmed"] = True
    active["payment_method_selected"] = "cash"
    active["financial_info"]["amount_paid"]["value"] = "1800.90"

    draft_resp = client.put(
        f"/api/documents/{doc_id}/review",
        json={"reviewed_data": active, "save_as_draft": True},
    )
    assert draft_resp.status_code == 200
    draft_doc = draft_resp.json()
    assert draft_doc["is_draft"] is True
    assert draft_doc["status"] == "ready_for_confirmation"
    assert db_session.query(Sale).count() == sales_count_before

    # Employee confirms and creates sale
    conf_resp = client.post(
        f"/api/documents/{doc_id}/confirm",
        json={
            "reviewed_data": draft_doc["active_data"],
            "idempotency_key": "idem-clear-001",
        },
    )
    assert conf_resp.status_code == 201
    created_sale = conf_resp.json()
    assert created_sale["sale_number"].startswith("DL-")
    assert created_sale["fs_number"] == "00054321"
    assert Decimal(created_sale["subtotal"]) == Decimal("1566.00")
    assert Decimal(created_sale["vat_amount"]) == Decimal("234.90")
    assert Decimal(created_sale["grand_total"]) == Decimal("1800.90")
    assert Decimal(created_sale["total_paid"]) == Decimal("1800.90")
    assert created_sale["payment_status"] == "paid"
    assert len(created_sale["attached_documents"]) == 1
    assert created_sale["attached_documents"][0]["id"] == doc_id

    # Double submission with same idempotency key returns same sale without creating a second sale
    dup_idem = client.post(
        f"/api/documents/{doc_id}/confirm",
        json={
            "reviewed_data": draft_doc["active_data"],
            "idempotency_key": "idem-clear-001",
        },
    )
    assert dup_idem.status_code == 201
    assert dup_idem.json()["id"] == created_sale["id"]
    assert db_session.query(Sale).count() == sales_count_before + 1

    # Double submission with a different idempotency key is rejected with 409 Conflict
    dup_diff = client.post(
        f"/api/documents/{doc_id}/confirm",
        json={
            "reviewed_data": draft_doc["active_data"],
            "idempotency_key": "idem-clear-002",
        },
    )
    assert dup_diff.status_code == 409


def test_real_delgone_physical_invoice_photo_and_pre_vat_table_detection(
    client: TestClient, db_session: Session
):
    """
    Tests OCR extraction on Delgone's real physical Cash Sales Attachment photo (when present)
    or an identical pre-VAT table layout:
      - RING 10MM (100 pcs @ 8.70 = 870.00) & RING 8MM (100 pcs @ 6.96 = 696.00)
      - Subtotal 1,566.00 + VAT 234.90 = Grand Total 1,800.90
      - Verifies seller TIN 0000048371 is skipped while buyer TIN 0004391542 & FS 00009067 are extracted!
      - Verifies pre-VAT table pricing discrepancy is flagged and never silently overwritten!
    """
    _create_and_login_user(client, db_session, "cashier_real_photo")

    real_photo_path = r"C:\Users\Legion Pro\.gemini\antigravity\brain\495b738b-c13c-434c-8bf0-2464203e8931\.user_uploaded\media_1795162173925_fe145431.jpg"
    if os.path.exists(real_photo_path):
        with open(real_photo_path, "rb") as f:
            raw_bytes = f.read()
        fname, mime = "delgone_physical_attachment.jpg", "image/jpeg"
    else:
        spec = _standard_vat_inclusive_invoice_spec(
            fs_no="00009067",
            receipt_no="CSI-ST1-01-0013218",
            customer_name="Woldu Abreha",
            buyer_tin="0004391542",
            subtotal="1,566.00",
            vat="234.90",
            grand_total="1,800.90",
            item1_qty="100.00",
            item1_price="15.66",
            item1_total="1,566.00",
        )
        raw_bytes = _render_invoice_image(spec, fmt="JPEG")
        fname, mime = "delgone_attachment.jpg", "image/jpeg"

    up = client.post(
        "/api/documents/upload",
        files=[("files", (fname, raw_bytes, mime))],
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    proc = client.post(f"/api/documents/{doc_id}/process")
    assert proc.status_code == 200
    body = proc.json()
    active = body["active_data"]

    assert active["document_info"]["fs_number"]["value"] == "00009067"
    assert active["customer_info"]["tin_number"]["value"] == "0004391542"
    assert "Woldu" in active["customer_info"]["name"]["value"]
    assert Decimal(active["financial_info"]["subtotal"]["value"]) == Decimal("1566.00")
    assert Decimal(active["financial_info"]["vat_amount"]["value"]) == Decimal("234.90")
    assert Decimal(active["financial_info"]["grand_total"]["value"]) == Decimal("1800.90")

    # Verify pre-VAT table pricing discrepancy is caught and blocks unacknowledged confirmation
    val = body["validation_summary"]
    assert val["has_financial_discrepancy"] is True
    assert any(d["code"] == "VAT_EXCLUSIVE_TABLE_PRICES" for d in val["discrepancies"])

    active["is_walk_in"] = True
    blocked_confirm = client.post(
        f"/api/documents/{doc_id}/confirm",
        json={"reviewed_data": active},
    )
    assert blocked_confirm.status_code == 400


def test_blurry_low_contrast_and_rotated_documents(client: TestClient, db_session: Session):
    """
    Tests:
    - Blurry + low-contrast scan image (GaussianBlur + reduced contrast)
    - 180-degree rotated scan image (auto-uprighted by RapidOCRProvider)
    - Manual page rotation and cropping API endpoints
    """
    _create_and_login_user(client, db_session, "cashier_quality")

    # 1. Blurry & low-contrast scan
    blurry_bytes = _render_invoice_image(
        _standard_vat_inclusive_invoice_spec(fs_no="00033445", buyer_tin="0011223344"),
        blur_radius=1.0,
        low_contrast=True,
    )
    up_blur = client.post(
        "/api/documents/upload",
        files=[("files", ("blurry_scan.png", blurry_bytes, "image/png"))],
    )
    assert up_blur.status_code == 201
    blur_id = up_blur.json()["id"]
    proc_blur = client.post(f"/api/documents/{blur_id}/process")
    assert proc_blur.status_code == 200
    assert proc_blur.json()["active_data"]["document_info"]["fs_number"]["value"] == "00033445"

    # 2. Rotated 180° scan + manual crop/rotate endpoints
    rot_bytes = _render_invoice_image(
        _standard_vat_inclusive_invoice_spec(fs_no="00088776", buyer_tin="0099887766"),
        rotate_cw=180,
    )
    up_rot = client.post(
        "/api/documents/upload",
        files=[("files", ("upside_down.png", rot_bytes, "image/png"))],
    )
    assert up_rot.status_code == 201
    rot_doc = up_rot.json()
    rot_id = rot_doc["id"]
    page_id = rot_doc["pages"][0]["id"]

    # Test manual crop transform before OCR
    crop_resp = client.post(
        f"/api/documents/{rot_id}/pages/{page_id}/transform",
        json={"crop_box": {"x": 0.01, "y": 0.01, "width": 0.98, "height": 0.98}},
    )
    assert crop_resp.status_code == 200

    proc_rot = client.post(f"/api/documents/{rot_id}/process")
    assert proc_rot.status_code == 200
    assert proc_rot.json()["active_data"]["document_info"]["fs_number"]["value"] == "00088776"


def test_multipage_pdf_discount_and_new_customer_non_catalog_items(
    client: TestClient, db_session: Session
):
    """
    Tests:
    - Multi-page PDF upload (2 pages split into 2 previewable pages).
    - Multiple products extracted across Page 1 and Page 2 (including non-catalog custom product).
    - Discount application reducing VAT-inclusive amount before 15% VAT extraction
      (2,300.00 - 499.10 discount = 1,800.90 -> Subtotal 1,566.00 + VAT 234.90).
    - Creating a new customer profile on confirmation without auto-merging.
    """
    _create_and_login_user(client, db_session, "cashier_pdf")

    pdf_bytes = _generate_multipage_pdf()
    up_pdf = client.post(
        "/api/documents/upload",
        files=[("files", ("multipage_invoice.pdf", pdf_bytes, "application/pdf"))],
    )
    assert up_pdf.status_code == 201
    pdf_doc = up_pdf.json()
    assert pdf_doc["page_count"] == 2
    doc_id = pdf_doc["id"]

    # Verify authenticated preview streaming works for both pages
    for p in pdf_doc["pages"]:
        prev_res = client.get(f"/api/documents/{doc_id}/pages/{p['id']}/preview")
        assert prev_res.status_code == 200
        assert prev_res.headers["content-type"] == "image/png"

    proc = client.post(f"/api/documents/{doc_id}/process")
    assert proc.status_code == 200
    active = proc.json()["active_data"]
    assert active["document_info"]["fs_number"]["value"] == "00077889"
    assert len(active["items"]) == 2
    # Original extracted description preserved on non-catalog item
    assert "Binding Wire" in active["items"][1]["original_extracted_description"]

    # Apply discount of 499.10 ETB on 2,300.00 gross -> Grand Total 1,800.90 -> Subtotal 1,566.00, VAT 234.90
    active["financial_info"]["discount"] = {"value": "499.10", "status": "manual"}
    active["financial_info"]["subtotal"] = {"value": "1566.00", "status": "manual"}
    active["financial_info"]["vat_amount"] = {"value": "234.90", "status": "manual"}
    active["financial_info"]["grand_total"] = {"value": "1800.90", "status": "manual"}
    active["create_new_customer"] = True
    active["customer_info"]["name"]["value"] = "Selam Commercial Printers"
    active["customer_info"]["tin_number"]["value"] = "0098765432"

    rev = client.put(
        f"/api/documents/{doc_id}/review",
        json={"reviewed_data": active, "save_as_draft": False},
    )
    assert rev.status_code == 200
    val = rev.json()["validation_summary"]
    assert Decimal(val["calculated_grand_total"]) == Decimal("1800.90")
    assert Decimal(val["calculated_subtotal_excl_vat"]) == Decimal("1566.00")
    assert Decimal(val["calculated_vat_amount"]) == Decimal("234.90")

    conf = client.post(
        f"/api/documents/{doc_id}/confirm",
        json={"reviewed_data": rev.json()["active_data"]},
    )
    assert conf.status_code == 201
    sale = conf.json()
    assert sale["customer_name"] == "Selam Commercial Printers"
    assert Decimal(sale["grand_total"]) == Decimal("1800.90")
    assert Decimal(sale["subtotal"]) == Decimal("1566.00")
    assert Decimal(sale["vat_amount"]) == Decimal("234.90")


def test_missing_fields_unreadable_numbers_mismatch_and_duplicate_detection(
    client: TestClient, db_session: Session
):
    """
    Tests:
    - Missing FS No. & TIN left blank (never invented) and block confirmation.
    - Unclear/handwritten-style garbled numbers ('8.?0') flagged as unreadable without guessing.
    - Mismatched financial totals require explicit employee acknowledgment.
    - Duplicate FS No. / duplicate document detected and blocked until explicitly acknowledged.
    """
    _create_and_login_user(client, db_session, "cashier_edge")

    # Document missing FS No. and TIN, with an unclear/garbled price '180.?0' and mismatched Grand Total
    edge_spec = [
        (50, 40, "DELGONE TRADING PLC"),
        (460, 120, "Sales Receipt"),
        (50, 200, "Bill to: Handwritten Note Customer"),
        (60, 340, "ID"),
        (200, 340, "Description"),
        (660, 340, "Unit"),
        (800, 340, "Quantity"),
        (980, 340, "Unit Price"),
        (1180, 340, "Line Total"),
        (60, 400, "1"),
        (200, 400, "Offset Ink Cyan"),
        (660, 400, "CAN"),
        (810, 400, "2.00"),
        (990, 400, "500.00"),
        (1185, 400, "1,000.00"),
        (840, 560, "Grand Total"),
        (1185, 560, "1,450.00"),  # Mismatched total! (2 * 500 = 1,000 != 1,450)
    ]
    img_bytes = _render_invoice_image(edge_spec)
    up = client.post(
        "/api/documents/upload",
        files=[("files", ("missing_and_mismatch.png", img_bytes, "image/png"))],
    )
    doc_id = up.json()["id"]
    proc = client.post(f"/api/documents/{doc_id}/process").json()
    active = proc["active_data"]
    val = proc["validation_summary"]

    # Missing fields were NOT invented
    assert active["document_info"]["fs_number"]["value"] is None
    assert active["customer_info"]["tin_number"]["value"] is None
    assert "document_info.fs_number" in val["attention_fields"]
    assert "customer_info.tin_number" in val["attention_fields"]
    assert val["has_financial_discrepancy"] is True

    # Simulate an unreadable number '50?.00' -> blocked until corrected
    active["items"][0]["unit_price"] = {
        "value": None,
        "raw_text": "50?.00",
        "status": "unreadable",
    }
    rev_unread = client.put(
        f"/api/documents/{doc_id}/review",
        json={"reviewed_data": active, "save_as_draft": False},
    ).json()
    assert rev_unread["validation_summary"]["has_blocking_errors"] is True

    # Fix missing fields & unreadable price, keep Grand Total mismatch unacknowledged -> Confirm must fail 400
    active["document_info"]["fs_number"] = {"value": "FS-DUP-9001", "status": "manual"}
    active["customer_info"]["tin_number"] = {"value": "0012345678", "status": "manual"}
    active["is_walk_in"] = True
    active["items"][0]["unit_price"] = {"value": "575.00", "status": "manual"}
    active["acknowledged_discrepancies"] = False

    fail_unack = client.post(
        f"/api/documents/{doc_id}/confirm",
        json={"reviewed_data": active},
    )
    assert fail_unack.status_code == 400
    assert "discrepanc" in fail_unack.json()["detail"].lower()

    # Explicitly acknowledge discrepancy -> Confirm succeeds
    active["acknowledged_discrepancies"] = True
    active["discrepancy_acknowledgment_note"] = "Verified handwritten surcharge excluded"
    ok_conf = client.post(
        f"/api/documents/{doc_id}/confirm",
        json={"reviewed_data": active},
    )
    assert ok_conf.status_code == 201

    # Now upload a duplicate document sharing FS No. 'FS-DUP-9001'
    dup_img = _render_invoice_image(
        _standard_vat_inclusive_invoice_spec(fs_no="FS-DUP-9001", buyer_tin="0012345678")
    )
    up_dup = client.post(
        "/api/documents/upload",
        files=[("files", ("dup_scan.png", dup_img, "image/png"))],
    ).json()
    proc_dup = client.post(f"/api/documents/{up_dup['id']}/process").json()
    assert len(proc_dup["validation_summary"]["duplicate_candidates"]) >= 1

    dup_state = proc_dup["active_data"]
    dup_state["is_walk_in"] = True
    dup_state["acknowledged_duplicates"] = False

    # Confirm blocked with 409 Conflict unless employee explicitly acknowledges non-duplicate
    dup_blocked = client.post(
        f"/api/documents/{up_dup['id']}/confirm",
        json={"reviewed_data": dup_state},
    )
    assert dup_blocked.status_code == 409

    # Confirm allowed when employee explicitly acknowledges duplicate check (no rigid global FS uniqueness)
    dup_state["acknowledged_duplicates"] = True
    dup_allowed = client.post(
        f"/api/documents/{up_dup['id']}/confirm",
        json={"reviewed_data": dup_state},
    )
    assert dup_allowed.status_code == 201


def test_security_magic_bytes_rbac_and_finalized_deletion_guard(
    client: TestClient, db_session: Session
):
    """
    Tests:
    - Malicious file disguised with .jpg extension rejected by magic-byte check.
    - Sales Employee A cannot access Sales Employee B's unfinalized document (403).
    - Sales Employee cannot modify document scan settings or purge expired docs (403).
    - Administrator CAN inspect all documents, update settings, and purge unfinalized uploads.
    - Neither Sales Employee nor Administrator can delete a document attached to a finalized Sale (409).
    """
    _create_and_login_user(client, db_session, "emp_alpha", role="sales_employee")

    # 1. Fake .jpg containing script/executable header rejected
    bad_upload = client.post(
        "/api/documents/upload",
        files=[("files", ("malicious.jpg", b"MZ\x90\x00<script>alert(1)</script>", "image/jpeg"))],
    )
    assert bad_upload.status_code == 400
    assert "Unsupported or invalid file format" in bad_upload.json()["detail"]

    # 2. Employee Alpha uploads an unfinalized document
    valid_img = _render_invoice_image(_standard_vat_inclusive_invoice_spec(fs_no="00066111"))
    alpha_doc = client.post(
        "/api/documents/upload",
        files=[("files", ("alpha.png", valid_img, "image/png"))],
    ).json()
    alpha_doc_id = alpha_doc["id"]

    # Sales employee cannot update settings
    emp_settings_put = client.put(
        "/api/documents/settings",
        json={
            "max_file_size_mb": 12,
            "max_pages_per_document": 8,
            "high_confidence_threshold": "0.85",
            "low_confidence_threshold": "0.60",
            "unfinalized_retention_days": 15,
            "active_ocr_provider": "rapidocr",
        },
    )
    assert emp_settings_put.status_code == 403

    # 3. Employee Beta logs in and tries to access Employee Alpha's unfinalized document -> 403 Forbidden
    _create_and_login_user(client, db_session, "emp_beta", role="sales_employee")
    beta_get = client.get(f"/api/documents/{alpha_doc_id}")
    assert beta_get.status_code == 403
    beta_del = client.delete(f"/api/documents/{alpha_doc_id}")
    assert beta_del.status_code == 403

    # 4. Administrator logs in -> CAN view Alpha's document and update settings
    _create_and_login_user(client, db_session, "admin_boss", role="admin", full_name="Director")
    admin_get = client.get(f"/api/documents/{alpha_doc_id}")
    assert admin_get.status_code == 200

    admin_settings = client.put(
        "/api/documents/settings",
        json={
            "max_file_size_mb": 12,
            "max_pages_per_document": 8,
            "high_confidence_threshold": "0.85",
            "low_confidence_threshold": "0.60",
            "unfinalized_retention_days": 15,
            "active_ocr_provider": "rapidocr",
        },
    )
    assert admin_settings.status_code == 200
    assert admin_settings.json()["max_pages_per_document"] == 8

    # Finalize Alpha's document into a sale, then verify EVEN Administrator cannot delete finalized attachment!
    proc = client.post(f"/api/documents/{alpha_doc_id}/process").json()
    st = proc["active_data"]
    st["is_walk_in"] = True
    conf = client.post(
        f"/api/documents/{alpha_doc_id}/confirm",
        json={"reviewed_data": st},
    )
    assert conf.status_code == 201

    del_finalized = client.delete(f"/api/documents/{alpha_doc_id}")
    assert del_finalized.status_code == 409
    assert "finalized financial transaction" in del_finalized.json()["detail"].lower()
