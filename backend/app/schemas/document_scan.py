import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field

DocumentProcessingStatus = Literal[
    "uploaded",
    "processing",
    "extraction_completed",
    "review_required",
    "ready_for_confirmation",
    "saved",
    "failed",
]

FieldConfidenceStatus = Literal[
    "high",
    "low",
    "missing",
    "unreadable",
    "invalid",
    "manual",
]


class BoundingBox(BaseModel):
    """Normalized [0..1] coordinates relative to a rendered document page."""

    page_number: int = Field(1, ge=1)
    x: float = Field(0.0, ge=0.0, le=1.0)
    y: float = Field(0.0, ge=0.0, le=1.0)
    width: float = Field(0.0, ge=0.0, le=1.0)
    height: float = Field(0.0, ge=0.0, le=1.0)


class ExtractedField(BaseModel):
    """Represents a single extracted or employee-edited field with confidence and source location."""

    value: Optional[Any] = None
    raw_text: Optional[str] = None
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)
    status: FieldConfidenceStatus = "missing"
    bbox: Optional[BoundingBox] = None
    notes: Optional[str] = None


class ProductMatchSuggestion(BaseModel):
    product_id: uuid.UUID
    name: str
    unit: str
    default_price: Decimal
    similarity_score: float = Field(..., ge=0.0, le=1.0)
    match_reason: str


class CustomerMatchSuggestion(BaseModel):
    customer_id: uuid.UUID
    name: str
    company_name: Optional[str] = None
    tin_number: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    similarity_score: float = Field(..., ge=0.0, le=1.0)
    match_reasons: List[str] = []


class ExtractedProductLine(BaseModel):
    line_index: int = 1
    item_code: Optional[str] = None
    description: ExtractedField = Field(default_factory=ExtractedField)
    original_extracted_description: Optional[str] = None
    quantity: ExtractedField = Field(default_factory=ExtractedField)
    unit: ExtractedField = Field(default_factory=ExtractedField)
    unit_price: ExtractedField = Field(default_factory=ExtractedField)
    line_total: ExtractedField = Field(default_factory=ExtractedField)
    discount: ExtractedField = Field(default_factory=ExtractedField)
    matched_product_id: Optional[uuid.UUID] = None
    suggested_products: List[ProductMatchSuggestion] = []
    bbox: Optional[BoundingBox] = None


class ExtractedDocumentInfo(BaseModel):
    document_type: ExtractedField = Field(default_factory=ExtractedField)
    document_date: ExtractedField = Field(default_factory=ExtractedField)
    fs_number: ExtractedField = Field(default_factory=ExtractedField)
    paper_receipt_number: ExtractedField = Field(default_factory=ExtractedField)
    invoice_number: ExtractedField = Field(default_factory=ExtractedField)
    other_references: ExtractedField = Field(default_factory=ExtractedField)


class ExtractedCustomerInfo(BaseModel):
    name: ExtractedField = Field(default_factory=ExtractedField)
    company_name: ExtractedField = Field(default_factory=ExtractedField)
    tin_number: ExtractedField = Field(default_factory=ExtractedField)
    phone: ExtractedField = Field(default_factory=ExtractedField)
    address: ExtractedField = Field(default_factory=ExtractedField)
    other_details: ExtractedField = Field(default_factory=ExtractedField)


class ExtractedFinancialInfo(BaseModel):
    subtotal: ExtractedField = Field(default_factory=ExtractedField)
    discount: ExtractedField = Field(default_factory=ExtractedField)
    vat_rate: ExtractedField = Field(default_factory=ExtractedField)
    vat_amount: ExtractedField = Field(default_factory=ExtractedField)
    grand_total: ExtractedField = Field(default_factory=ExtractedField)
    amount_paid: ExtractedField = Field(default_factory=ExtractedField)
    outstanding_balance: ExtractedField = Field(default_factory=ExtractedField)
    payment_method: ExtractedField = Field(default_factory=ExtractedField)
    amount_in_words: ExtractedField = Field(default_factory=ExtractedField)
    vat_pricing_warning: Optional[str] = None


class OCRTextRegion(BaseModel):
    page_number: int
    text: str
    confidence: float
    bbox: BoundingBox


class DocumentExtractionState(BaseModel):
    """Complete structured state for extracted or employee-reviewed document fields."""

    document_info: ExtractedDocumentInfo = Field(default_factory=ExtractedDocumentInfo)
    customer_info: ExtractedCustomerInfo = Field(default_factory=ExtractedCustomerInfo)
    items: List[ExtractedProductLine] = []
    financial_info: ExtractedFinancialInfo = Field(default_factory=ExtractedFinancialInfo)
    suggested_customers: List[CustomerMatchSuggestion] = []

    # Review & Confirmation decisions (controlled exclusively by employee)
    selected_customer_id: Optional[uuid.UUID] = None
    is_walk_in: bool = False
    create_new_customer: bool = False
    record_payment_confirmed: bool = False
    payment_method_selected: Literal[
        "cash", "bank_transfer", "telebirr", "cbe_birr", "credit"
    ] = "credit"
    payment_reference: Optional[str] = None
    notes: Optional[str] = None

    # Discrepancy and duplicate acknowledgments
    acknowledged_discrepancies: bool = False
    discrepancy_acknowledgment_note: Optional[str] = None
    acknowledged_duplicates: bool = False


class ValidationDiscrepancy(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    field_path: str
    stated_value: Optional[str] = None
    calculated_value: Optional[str] = None
    message: str


class DuplicateSaleCandidate(BaseModel):
    sale_id: uuid.UUID
    sale_number: str
    fs_number: Optional[str] = None
    paper_receipt_number: Optional[str] = None
    customer_name: Optional[str] = None
    sale_date: datetime
    grand_total: Decimal
    payment_status: str
    match_reasons: List[str] = []


class DocumentValidationSummary(BaseModel):
    calculated_gross_inclusive: Decimal = Decimal("0.00")
    calculated_discount: Decimal = Decimal("0.00")
    calculated_subtotal_excl_vat: Decimal = Decimal("0.00")
    calculated_vat_rate: Decimal = Decimal("0.1500")
    calculated_vat_amount: Decimal = Decimal("0.00")
    calculated_grand_total: Decimal = Decimal("0.00")
    calculated_amount_paid: Decimal = Decimal("0.00")
    calculated_outstanding_balance: Decimal = Decimal("0.00")
    discrepancies: List[ValidationDiscrepancy] = []
    duplicate_candidates: List[DuplicateSaleCandidate] = []
    duplicate_document_ids: List[uuid.UUID] = []
    attention_fields: List[str] = []
    has_financial_discrepancy: bool = False
    has_unacknowledged_discrepancy: bool = False
    has_unacknowledged_duplicates: bool = False
    has_blocking_errors: bool = True
    blocking_reasons: List[str] = []


class ScannedDocumentPageResponse(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    page_number: int
    original_filename: str
    mime_type: str
    file_size_bytes: int
    width_px: int
    height_px: int
    rotation_degrees: int
    preview_url: str
    original_url: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PageTransformInput(BaseModel):
    rotate_degrees: Optional[int] = Field(
        None, description="Additional clockwise rotation: 90, 180, 270, or -90"
    )
    crop_box: Optional[Dict[str, float]] = Field(
        None,
        description="Normalized crop rectangle {x, y, width, height} in [0..1]",
    )


class ScannedDocumentDetailResponse(BaseModel):
    id: uuid.UUID
    status: DocumentProcessingStatus
    is_draft: bool
    ocr_provider: Optional[str] = None
    document_type_detected: Optional[str] = None
    page_count: int
    total_size_bytes: int
    extracted_data: Optional[DocumentExtractionState] = None
    reviewed_data: Optional[DocumentExtractionState] = None
    active_data: Optional[DocumentExtractionState] = None
    validation_summary: Optional[DocumentValidationSummary] = None
    ocr_regions: List[OCRTextRegion] = []
    error_message: Optional[str] = None
    sale_id: Optional[uuid.UUID] = None
    sale_number: Optional[str] = None
    uploaded_by: uuid.UUID
    uploaded_by_name: str
    processed_by: Optional[uuid.UUID] = None
    confirmed_by: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime
    processed_at: Optional[datetime] = None
    confirmed_at: Optional[datetime] = None
    pages: List[ScannedDocumentPageResponse] = []


class ScannedDocumentSummaryResponse(BaseModel):
    id: uuid.UUID
    status: DocumentProcessingStatus
    is_draft: bool
    ocr_provider: Optional[str] = None
    document_type_detected: Optional[str] = None
    page_count: int
    total_size_bytes: int
    fs_number: Optional[str] = None
    customer_name: Optional[str] = None
    grand_total: Optional[str] = None
    sale_id: Optional[uuid.UUID] = None
    sale_number: Optional[str] = None
    uploaded_by: uuid.UUID
    uploaded_by_name: str
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ScannedDocumentListResponse(BaseModel):
    items: List[ScannedDocumentSummaryResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class DocumentReviewUpdateInput(BaseModel):
    """Payload submitted when an employee edits fields, validates, or clicks Save as Draft."""

    reviewed_data: DocumentExtractionState
    save_as_draft: bool = False


class DocumentConfirmInput(BaseModel):
    """Payload submitted when an employee clicks Confirm and Create Sale."""

    reviewed_data: DocumentExtractionState
    idempotency_key: Optional[str] = Field(None, max_length=100)


class DocumentScanSettingsResponse(BaseModel):
    max_file_size_mb: int
    max_pages_per_document: int
    high_confidence_threshold: Decimal
    low_confidence_threshold: Decimal
    unfinalized_retention_days: int
    active_ocr_provider: str
    available_ocr_providers: List[str] = ["rapidocr", "tesseract"]
    updated_at: Optional[datetime] = None


class DocumentScanSettingsUpdate(BaseModel):
    max_file_size_mb: int = Field(10, ge=1, le=25)
    max_pages_per_document: int = Field(10, ge=1, le=25)
    high_confidence_threshold: Decimal = Field(Decimal("0.85"), ge=Decimal("0.50"), le=Decimal("0.99"))
    low_confidence_threshold: Decimal = Field(Decimal("0.60"), ge=Decimal("0.20"), le=Decimal("0.90"))
    unfinalized_retention_days: int = Field(30, ge=1, le=365)
    active_ocr_provider: Literal["rapidocr", "tesseract"] = "rapidocr"


class AttachedDocumentBrief(BaseModel):
    id: uuid.UUID
    page_count: int
    document_type_detected: Optional[str] = None
    uploaded_by_name: str
    created_at: datetime
    confirmed_at: Optional[datetime] = None
