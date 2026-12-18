# Delgone Digital Sales Ledger — Document Scanning & Automatic Data Extraction

**Organization:** Delgone Trading PLC — Addis Ababa, Ethiopia  
**Feature Module:** Document Scanning, Modular OCR, Review & Financial Validation  

---

## 1. Document Scanning Workflow

The Document Scanning module reduces manual counter entry while preserving strict employee oversight and financial immutability. **No sale is ever automatically finalized without explicit employee confirmation.**

```mermaid
flowchart LR
    A["Step 1: Scan / Upload<br/>(Camera, Image, PDF)"] --> B["Step 2: Modular OCR<br/>& Spatial Parsing"]
    B --> C["Step 3: Review Screen<br/>(Confidence & Source Highlight)"]
    C --> D["Step 4: Correct, Match<br/>& VAT Validation"]
    D --> E{"Save Action"}
    E -->|Save as Draft| F["Draft Stored<br/>(Resumable)"]
    E -->|Confirm & Create Sale| G["Existing Sales Workflow<br/>+ Original Scan Attached"]
```

### Processing Lifecycle States
1. **Uploaded (`uploaded`)**: Pages validated and stored in private storage; ready for rotation, cropping, page replacement, or OCR execution.
2. **Processing (`processing`)**: OCR engine is reading pages and running extraction.
3. **Extraction Completed (`extraction_completed`)**: Machine OCR finished; transitioning into validation.
4. **Review Required (`review_required`)**: One or more fields are missing, low-confidence, unreadable, mismatched, or have potential duplicates requiring employee review.
5. **Ready for Confirmation (`ready_for_confirmation`)**: All required fields, VAT-inclusive calculations, and checks are satisfied.
6. **Saved (`saved`)**: Employee confirmed the transaction; a sequential `DL-YYYY-XXXX` sale was created and linked permanently to the original document.
7. **Failed (`failed`)**: OCR could not read any text (e.g., blank or severely damaged image); allows retry, page replacement, or manual entry fallback.

---

## 2. OCR Technology & Modular Architecture

- **Primary Built-in Engine (`RapidOCRProvider`)**:
  - Powered by `rapidocr-onnxruntime` (PaddleOCR v4 detection, orientation classification, and CRNN recognition models running locally on CPU via `onnxruntime`).
  - Requires **zero external paid API keys**, **zero cloud data transmission of sensitive financial documents**, and **zero system-level binary installations** on Windows or Render's Python runtime.
  - Produces normalized `[0..1]` bounding-box coordinates (`page_number, x, y, width, height`) and per-line confidence scores (`0.0..1.0`).
  - Includes adaptive low-quality scan enhancement (`autocontrast` + `UnsharpMask` + upscaling) and automatic `90° / 180° / 270°` rotation recovery.
- **PDF Rendering & Hybrid Fallback (`pypdf` + `pypdfium2`)**:
  - Multi-page PDFs are validated for encryption/corruption and rendered at ~216 DPI (`scale=3.0`) to crisp PNG page previews via `pypdfium2` (Google PDFium), with embedded digital text fallback via `pypdf`.
- **Pluggable Provider Registry (`backend/app/services/ocr_provider.py`)**:
  - Implements `BaseOCRProvider` with `register_ocr_provider()` and `get_ocr_provider()`.
  - Includes `TesseractOCRProvider` (`provider_name="tesseract"`) and allows future cloud/vision providers to be plugged in without touching API routes or review logic.

---

## 3. Supported File Formats & Upload Validation

- **Supported Formats**: `JPG / JPEG` (`image/jpeg`), `PNG` (`image/png`), and single- or multi-page `PDF` (`application/pdf`).
- **Binary Magic-Byte Verification**: File extensions and client `Content-Type` headers are **never** trusted. `detect_mime_from_magic_bytes()` inspects raw headers (`\xFF\xD8\xFF`, `\x89PNG\r\n\x1a\n`, `%PDF-`) and verifies structural decoding via Pillow (`Image.verify()`, `MAX_IMAGE_PIXELS = 36,000,000` decompression-bomb guard) and `pypdf`.
- **Configurable Limits**: Default `10 MB` max file size and `10 pages` max per document (configurable by Administrators under **Scan Document → Scan Settings**).

---

## 4. Extracted Information

When present on the document, the spatial parser (`backend/app/services/document_parser.py`) extracts:

- **Document Information**: Document type (e.g., *Cash Sales Attachment*, *Credit Sales Attachment*, *Fiscal Receipt*), document date, **FS No.** (preserving leading zeros), paper receipt number, invoice/reference number, and station/store references.
- **Customer Information**: Customer name, company/business name, **Buyer TIN** (explicitly excluding Delgone Trading PLC's own header seller TIN `0000048371`), phone number (excluding Delgone's `0115150122`), and address.
- **Product Lines**: Item ID/code, product description (preserving `original_extracted_description`), unit of measurement, quantity, unit price, discount, and stated line total across single or multiple pages.
- **Financial Information**: Stated Subtotal, Discount, VAT rate, VAT amount, Grand Total, Payment Method, Amount in Words, Amount Paid, and Outstanding Balance.

**Missing or Unclear Fields**: Missing fields remain blank (`status: "missing"`). Garbled tokens (e.g. `8.?0`) are flagged (`status: "unreadable"` or `"invalid"`) and never replaced with invented values.

---

## 5. Catalog Matching, Financial Validation & VAT-Inclusive Pricing

### Customer & Product Matching
- **Customers**: Matches against active customers by exact TIN, normalized 9-digit Ethiopian phone suffix, and fuzzy name/company similarity (`difflib.SequenceMatcher`). Suggestions are presented to the employee to select an existing customer, create a new customer, or mark as Walk-in. **Customer records are never automatically merged.**
- **Products**: Suggests matching active catalog items per line while preserving the original extracted description and allowing manual unlinked items. **Uncertain matches are never auto-selected.**

### Delgone 15% VAT-Inclusive Handling
All entered ledger unit prices follow Delgone Trading PLC's VAT-inclusive price list:
- $\text{Grand Total (VAT-inclusive)} = \sum(\text{Quantity} \times \text{Unit Price}) - \text{Discount}$
- $\text{Subtotal (excluding VAT)} = \text{round}(\text{Grand Total} / 1.15, 2)$
- $\text{VAT (15\%)} = \text{Grand Total} - \text{Subtotal (excluding VAT)}$

**Safeguard for Pre-VAT Printed Attachments**: When an ERP-printed attachment lists VAT-exclusive unit prices in the item table and adds `+15% VAT` at the bottom (so $\sum \text{Line Totals} = \text{Stated Subtotal} < \text{Stated Grand Total}$), the validator preserves the raw extracted numbers, flags `VAT_EXCLUSIVE_TABLE_PRICES`, and offers an explicit employee-triggered **"Convert Line Prices (× 1.15)"** action so VAT is never calculated twice.

### Discrepancy Rules
- Line totals ($\text{Qty} \times \text{Unit Price}$), Subtotal, VAT rate, VAT amount, Grand Total, Amount Paid, and Outstanding Balance are compared against document-stated values using exact Python `Decimal` arithmetic.
- Any mismatch highlights the affected fields and blocks confirmation until the employee either corrects the numbers or explicitly checks the discrepancy acknowledgment box.

---

## 6. Duplicate Document Detection

Before confirmation, `detect_duplicate_sales()` checks existing ledger transactions for:
1. Matching **FS No.** (flagged for employee inspection without imposing a hard global DB uniqueness constraint).
2. Matching **Paper Receipt / Reference Number** or existing **Sales ID (`DL-YYYY-XXXX`)**.
3. Same **Customer + Transaction Date**.
4. Similar **Product Descriptions + Grand Total ($\pm 1.00\text{ ETB}$)**.
5. Identical file **SHA-256 hash** previously confirmed on another sale.

Employees can click **Inspect Existing Sale** and must explicitly confirm non-duplication before creating a new sale.

---

## 7. Document Storage, Security & RBAC Permissions

- **Private Storage**: Files are stored outside any web static directory (`backend/storage/documents/`, excluded via `.gitignore`) using random UUID keys (`{uuid4}.jpg/.png/.pdf`). Internal filesystem paths are never returned in API responses.
- **Strict Path Containment**: `resolve_storage_path()` rejects `..`, `/`, `\`, and verifies `os.path.commonpath`.
- **Authenticated Streaming**: Preview and original endpoints (`/api/documents/{id}/pages/{page_id}/preview` and `/original`) require valid authentication, enforce RBAC ownership checks, and set `Cache-Control: private, no-store`.
- **Sensitive Log Exclusion**: Raw OCR text, customer TINs/phones, and extracted payloads are never written to application logs.
- **RBAC Enforcement**:
  - `sales_employee`: Can upload, scan, review, save drafts, and confirm sales for **their own** uploaded documents; blocked (`403 Forbidden`) from accessing other employees' unfinalized scans or modifying system scan settings.
  - `admin`: Can view all document records, configure upload/confidence/retention settings, and purge expired unfinalized uploads.
- **Immutability of Finalized Financial Attachments**: Once a document is confirmed and attached to a sale (`sale_id IS NOT NULL`), deletion and page modification are **permanently blocked (`409 Conflict`)** for all roles, including Administrators.

---

## 8. Known OCR Limitations & Manual Fallback Procedure

### Known Limitations
- **Handwritten Additions**: Cursive, faint pencil, or overlapping handwritten notes/numbers have lower recognition accuracy than printed thermal or laser text and may be flagged as `Low Confidence` or `Unreadable`.
- **Watermarks & Stamps**: Heavy ink stamps or diagonal watermarks crossing decimal points (e.g., `.` read as `,`) are mitigated by monetary parser heuristics and line-math cross-checks, but should always be verified on the Review Screen.
- **Severe Blur / Glare / Creases**: Folded thermal paper or camera glare can obscure digits in FS numbers or TINs.

### Manual Fallback Procedure
1. If OCR fails or produces low-quality results, first try rotating/cropping the preview or re-capturing under brighter lighting and clicking **Retry OCR Extraction**.
2. Click **Enter Fields Manually (Keep Document Attached)** on the Scan Document screen to type the sale details directly alongside the preview while still attaching the original scan to the resulting sale.
3. Alternatively, click **Go to Standard New Sale** (`/sales/new`) to record the transaction via the standard counter terminal.
