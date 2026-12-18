export type DocumentProcessingStatus =
  | 'uploaded'
  | 'processing'
  | 'extraction_completed'
  | 'review_required'
  | 'ready_for_confirmation'
  | 'saved'
  | 'failed';

export type FieldConfidenceStatus =
  | 'high'
  | 'low'
  | 'missing'
  | 'unreadable'
  | 'invalid'
  | 'manual';

export interface BoundingBox {
  page_number: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface ExtractedField<T = any> {
  value?: T | null;
  raw_text?: string | null;
  confidence?: number | null;
  status: FieldConfidenceStatus;
  bbox?: BoundingBox | null;
  notes?: string | null;
}

export interface ProductMatchSuggestion {
  product_id: string;
  name: string;
  unit: string;
  default_price: number | string;
  similarity_score: number;
  match_reason: string;
}

export interface CustomerMatchSuggestion {
  customer_id: string;
  name: string;
  company_name?: string | null;
  tin_number?: string | null;
  phone?: string | null;
  address?: string | null;
  similarity_score: number;
  match_reasons: string[];
}

export interface ExtractedProductLine {
  line_index: number;
  item_code?: string | null;
  description: ExtractedField<string>;
  original_extracted_description?: string | null;
  quantity: ExtractedField<string | number>;
  unit: ExtractedField<string>;
  unit_price: ExtractedField<string | number>;
  line_total: ExtractedField<string | number>;
  discount: ExtractedField<string | number>;
  matched_product_id?: string | null;
  suggested_products: ProductMatchSuggestion[];
  bbox?: BoundingBox | null;
}

export interface ExtractedDocumentInfo {
  document_type: ExtractedField<string>;
  document_date: ExtractedField<string>;
  fs_number: ExtractedField<string>;
  paper_receipt_number: ExtractedField<string>;
  invoice_number: ExtractedField<string>;
  other_references: ExtractedField<string>;
}

export interface ExtractedCustomerInfo {
  name: ExtractedField<string>;
  company_name: ExtractedField<string>;
  tin_number: ExtractedField<string>;
  phone: ExtractedField<string>;
  address: ExtractedField<string>;
  other_details: ExtractedField<string>;
}

export interface ExtractedFinancialInfo {
  subtotal: ExtractedField<string | number>;
  discount: ExtractedField<string | number>;
  vat_rate: ExtractedField<string | number>;
  vat_amount: ExtractedField<string | number>;
  grand_total: ExtractedField<string | number>;
  amount_paid: ExtractedField<string | number>;
  outstanding_balance: ExtractedField<string | number>;
  payment_method: ExtractedField<string>;
  amount_in_words: ExtractedField<string>;
  vat_pricing_warning?: string | null;
}

export interface OCRTextRegion {
  page_number: number;
  text: string;
  confidence: number;
  bbox: BoundingBox;
}

export interface DocumentExtractionState {
  document_info: ExtractedDocumentInfo;
  customer_info: ExtractedCustomerInfo;
  items: ExtractedProductLine[];
  financial_info: ExtractedFinancialInfo;
  suggested_customers: CustomerMatchSuggestion[];
  selected_customer_id?: string | null;
  is_walk_in: boolean;
  create_new_customer: boolean;
  record_payment_confirmed: boolean;
  payment_method_selected: 'cash' | 'bank_transfer' | 'telebirr' | 'cbe_birr' | 'credit';
  payment_reference?: string | null;
  notes?: string | null;
  acknowledged_discrepancies: boolean;
  discrepancy_acknowledgment_note?: string | null;
  acknowledged_duplicates: boolean;
}

export interface ValidationDiscrepancy {
  code: string;
  severity: 'error' | 'warning';
  field_path: string;
  stated_value?: string | null;
  calculated_value?: string | null;
  message: string;
}

export interface DuplicateSaleCandidate {
  sale_id: string;
  sale_number: string;
  fs_number?: string | null;
  paper_receipt_number?: string | null;
  customer_name?: string | null;
  sale_date: string;
  grand_total: number | string;
  payment_status: string;
  match_reasons: string[];
}

export interface DocumentValidationSummary {
  calculated_gross_inclusive: number | string;
  calculated_discount: number | string;
  calculated_subtotal_excl_vat: number | string;
  calculated_vat_rate: number | string;
  calculated_vat_amount: number | string;
  calculated_grand_total: number | string;
  calculated_amount_paid: number | string;
  calculated_outstanding_balance: number | string;
  discrepancies: ValidationDiscrepancy[];
  duplicate_candidates: DuplicateSaleCandidate[];
  duplicate_document_ids: string[];
  attention_fields: string[];
  has_financial_discrepancy: boolean;
  has_unacknowledged_discrepancy: boolean;
  has_unacknowledged_duplicates: boolean;
  has_blocking_errors: boolean;
  blocking_reasons: string[];
}

export interface ScannedDocumentPage {
  id: string;
  document_id: string;
  page_number: number;
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  width_px: number;
  height_px: number;
  rotation_degrees: number;
  preview_url: string;
  original_url: string;
  created_at: string;
}

export interface ScannedDocumentDetail {
  id: string;
  status: DocumentProcessingStatus;
  is_draft: boolean;
  ocr_provider?: string | null;
  document_type_detected?: string | null;
  page_count: number;
  total_size_bytes: number;
  extracted_data?: DocumentExtractionState | null;
  reviewed_data?: DocumentExtractionState | null;
  active_data?: DocumentExtractionState | null;
  validation_summary?: DocumentValidationSummary | null;
  ocr_regions: OCRTextRegion[];
  error_message?: string | null;
  sale_id?: string | null;
  sale_number?: string | null;
  uploaded_by: string;
  uploaded_by_name: string;
  processed_by?: string | null;
  confirmed_by?: string | null;
  created_at: string;
  updated_at: string;
  processed_at?: string | null;
  confirmed_at?: string | null;
  pages: ScannedDocumentPage[];
}

export interface ScannedDocumentSummary {
  id: string;
  status: DocumentProcessingStatus;
  is_draft: boolean;
  ocr_provider?: string | null;
  document_type_detected?: string | null;
  page_count: number;
  total_size_bytes: number;
  fs_number?: string | null;
  customer_name?: string | null;
  grand_total?: string | null;
  sale_id?: string | null;
  sale_number?: string | null;
  uploaded_by: string;
  uploaded_by_name: string;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScannedDocumentListResponse {
  items: ScannedDocumentSummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface DocumentScanSettings {
  max_file_size_mb: number;
  max_pages_per_document: number;
  high_confidence_threshold: number | string;
  low_confidence_threshold: number | string;
  unfinalized_retention_days: number;
  active_ocr_provider: 'rapidocr' | 'tesseract';
  available_ocr_providers: string[];
  updated_at?: string | null;
}

export interface AttachedDocumentBrief {
  id: string;
  page_count: number;
  document_type_detected?: string | null;
  uploaded_by_name: string;
  created_at: string;
  confirmed_at?: string | null;
}
