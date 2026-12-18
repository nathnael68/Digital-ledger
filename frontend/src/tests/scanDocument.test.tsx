import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { BrowserRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ScanDocumentPage } from '../pages/ScanDocumentPage';
import * as AuthContext from '../context/AuthContext';
import { documentScanService } from '../services/documentScanService';
import { ScannedDocumentDetail } from '../types/documentScan';

const mockProcessedDocument: ScannedDocumentDetail = {
  id: 'doc-uuid-101',
  status: 'review_required',
  is_draft: false,
  ocr_provider: 'rapidocr',
  document_type_detected: 'Cash Sales Attachment',
  page_count: 1,
  total_size_bytes: 145000,
  uploaded_by: 'emp-1',
  uploaded_by_name: 'Almaz Cashier',
  created_at: '2026-12-08T08:00:00Z',
  updated_at: '2026-12-08T08:01:00Z',
  processed_at: '2026-12-08T08:01:00Z',
  ocr_regions: [],
  pages: [
    {
      id: 'page-uuid-1',
      document_id: 'doc-uuid-101',
      page_number: 1,
      original_filename: 'invoice.jpg',
      mime_type: 'image/jpeg',
      file_size_bytes: 145000,
      width_px: 1200,
      height_px: 900,
      rotation_degrees: 0,
      preview_url: '/documents/doc-uuid-101/pages/page-uuid-1/preview',
      original_url: '/documents/doc-uuid-101/pages/page-uuid-1/original',
      created_at: '2026-12-08T08:00:00Z',
    },
  ],
  active_data: {
    document_info: {
      document_type: { value: 'Cash Sales Attachment', status: 'high', confidence: 0.96 },
      document_date: { value: '2026-11-19', status: 'high', confidence: 0.98 },
      fs_number: { value: '00009067', status: 'high', confidence: 0.91 },
      paper_receipt_number: { value: 'CSI-ST1-01-0013218', status: 'high', confidence: 0.99 },
      invoice_number: { value: 'CSI-ST1-01-0013218', status: 'high', confidence: 0.99 },
      other_references: { value: 'Station: STATION1', status: 'high', confidence: 0.98 },
    },
    customer_info: {
      name: { value: 'Woldu Abreha', status: 'high', confidence: 0.99 },
      company_name: { value: null, status: 'missing' },
      tin_number: { value: '0004391542', status: 'high', confidence: 0.99 },
      phone: { value: null, status: 'missing' },
      address: { value: null, status: 'missing' },
      other_details: { value: null, status: 'missing' },
    },
    items: [
      {
        line_index: 1,
        item_code: '373',
        description: { value: 'RING 10MM', status: 'high', confidence: 0.98 },
        original_extracted_description: 'RING 10MM',
        quantity: { value: '1', status: 'high', confidence: 0.99 },
        unit: { value: 'pcs', status: 'high', confidence: 0.98 },
        unit_price: { value: '1800.90', status: 'high', confidence: 0.95 },
        line_total: { value: '1800.90', status: 'high', confidence: 0.99 },
        discount: { value: null, status: 'missing' },
        matched_product_id: null,
        suggested_products: [
          {
            product_id: 'prod-1',
            name: 'RING 10MM',
            unit: 'pcs',
            default_price: '10.00',
            similarity_score: 1.0,
            match_reason: 'Exact product name match',
          },
        ],
      },
    ],
    financial_info: {
      subtotal: { value: '1566.00', status: 'high', confidence: 0.99 },
      discount: { value: null, status: 'missing' },
      vat_rate: { value: '0.1500', status: 'high', confidence: 0.99 },
      vat_amount: { value: '234.90', status: 'high', confidence: 0.99 },
      grand_total: { value: '1800.90', status: 'high', confidence: 0.99 },
      amount_paid: { value: null, status: 'missing' },
      outstanding_balance: { value: null, status: 'missing' },
      payment_method: { value: null, status: 'missing' },
      amount_in_words: {
        value: 'One Thousand Eight Hundred and Ninety Cents',
        status: 'high',
        confidence: 0.95,
      },
    },
    suggested_customers: [],
    selected_customer_id: null,
    is_walk_in: true,
    create_new_customer: false,
    record_payment_confirmed: false,
    payment_method_selected: 'credit',
    payment_reference: null,
    notes: null,
    acknowledged_discrepancies: false,
    discrepancy_acknowledgment_note: null,
    acknowledged_duplicates: false,
  },
  validation_summary: {
    calculated_gross_inclusive: '1800.90',
    calculated_discount: '0.00',
    calculated_subtotal_excl_vat: '1566.00',
    calculated_vat_rate: '0.1500',
    calculated_vat_amount: '234.90',
    calculated_grand_total: '1800.90',
    calculated_amount_paid: '0.00',
    calculated_outstanding_balance: '1800.90',
    discrepancies: [],
    duplicate_candidates: [],
    duplicate_document_ids: [],
    attention_fields: [],
    has_financial_discrepancy: false,
    has_unacknowledged_discrepancy: false,
    has_unacknowledged_duplicates: false,
    has_blocking_errors: false,
    blocking_reasons: [],
  },
};

describe('ScanDocumentPage Component', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(AuthContext, 'useAuth').mockReturnValue({
      user: {
        id: 'emp-1',
        username: 'almaz',
        full_name: 'Almaz Cashier',
        role: 'sales_employee',
        is_active: true,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
      isLoading: false,
      isAuthenticated: true,
      login: vi.fn(),
      logout: vi.fn(),
      refreshProfile: vi.fn(),
    });

    vi.spyOn(documentScanService, 'getSettings').mockResolvedValue({
      max_file_size_mb: 10,
      max_pages_per_document: 10,
      high_confidence_threshold: '0.85',
      low_confidence_threshold: '0.60',
      unfinalized_retention_days: 30,
      active_ocr_provider: 'rapidocr',
      available_ocr_providers: ['rapidocr', 'tesseract'],
    });
    vi.spyOn(documentScanService, 'fetchAuthenticatedBlobUrl').mockResolvedValue(
      'blob:http://localhost/mock-preview'
    );
  });

  it('renders 5-step guided scan dropzone and hides Admin Scan Settings from Sales Employee', async () => {
    render(
      <BrowserRouter>
        <ScanDocumentPage />
      </BrowserRouter>
    );

    expect(screen.getByText(/Scan Document & Auto-Extract/i)).toBeInTheDocument();
    expect(screen.getByText(/Phone Camera Scan/i)).toBeInTheDocument();
    expect(screen.getByText(/Upload Image \/ PDF/i)).toBeInTheDocument();
    expect(screen.queryByText(/Scan Settings/i)).not.toBeInTheDocument();
  });

  it('uploads document, runs OCR extraction, displays VAT-inclusive review, and confirms sale', async () => {
    const uploadedStub: ScannedDocumentDetail = {
      ...mockProcessedDocument,
      status: 'uploaded',
      active_data: null,
      validation_summary: null,
    };

    vi.spyOn(documentScanService, 'uploadDocuments').mockResolvedValue(uploadedStub);
    vi.spyOn(documentScanService, 'processOcr').mockResolvedValue(mockProcessedDocument);
    vi.spyOn(documentScanService, 'saveReview').mockResolvedValue({
      ...mockProcessedDocument,
      status: 'ready_for_confirmation',
    });
    const confirmSpy = vi
      .spyOn(documentScanService, 'confirmAndCreateSale')
      .mockResolvedValue({
        id: 'sale-created-1',
        sale_number: 'DL-2026-0099',
        fs_number: '00009067',
        sale_date: '2026-12-08T08:02:00Z',
        subtotal: '1566.00',
        discount: '0.00',
        vat_rate: '0.1500',
        vat_amount: '234.90',
        grand_total: '1800.90',
        total_paid: '0.00',
        outstanding_balance: '1800.90',
        payment_status: 'credit',
        created_by: 'emp-1',
        created_by_name: 'Almaz Cashier',
        created_at: '2026-12-08T08:02:00Z',
        updated_at: '2026-12-08T08:02:00Z',
        items: [],
        payments: [],
        attached_documents: [
          {
            id: 'doc-uuid-101',
            page_count: 1,
            document_type_detected: 'Cash Sales Attachment',
            uploaded_by_name: 'Almaz Cashier',
            created_at: '2026-12-08T08:00:00Z',
          },
        ],
      });
    vi.spyOn(documentScanService, 'getDocument').mockResolvedValue({
      ...mockProcessedDocument,
      status: 'saved',
      sale_id: 'sale-created-1',
      sale_number: 'DL-2026-0099',
    });

    const { container } = render(
      <BrowserRouter>
        <ScanDocumentPage />
      </BrowserRouter>
    );

    const fileInputs = container.querySelectorAll('input[type="file"]');
    const uploadInput = fileInputs[1] as HTMLInputElement;
    const mockFile = new File(['dummy-jpeg-bytes'], 'invoice.jpg', { type: 'image/jpeg' });
    fireEvent.change(uploadInput, { target: { files: [mockFile] } });

    await waitFor(() => {
      expect(screen.getByText(/Run Automatic Extraction/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText(/Run Automatic Extraction/i));

    await waitFor(() => {
      expect(screen.getByDisplayValue('00009067')).toBeInTheDocument();
      expect(screen.getByDisplayValue('0004391542')).toBeInTheDocument();
      expect(screen.getByDisplayValue('Woldu Abreha')).toBeInTheDocument();
      expect(screen.getByDisplayValue('RING 10MM')).toBeInTheDocument();
    });

    // Click Confirm and Create Sale -> opens final confirmation modal (never auto-saves without confirmation)
    fireEvent.click(screen.getByText('Confirm and Create Sale'));

    await waitFor(() => {
      expect(screen.getByText('Confirm & Create Ledger Sale')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText('Confirm & Create Sale'));

    await waitFor(() => {
      expect(confirmSpy).toHaveBeenCalledTimes(1);
      expect(
        screen.getByText(/Confirmed Sale Created & Document Attached/i)
      ).toBeInTheDocument();
    });
  });
});
