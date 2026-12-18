import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  ScanLine,
  Camera,
  Upload,
  FileText,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  Trash2,
  FolderOpen,
  Settings,
  ArrowRight,
  Plus,
  Sparkles,
  Shield,
  X,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { documentScanService } from '../services/documentScanService';
import {
  BoundingBox,
  DocumentExtractionState,
  DocumentProcessingStatus,
  DocumentScanSettings,
  ScannedDocumentDetail,
  ScannedDocumentSummary,
} from '../types/documentScan';
import { SaleDetail } from '../types/sale';
import { CameraCaptureModal } from '../components/CameraCaptureModal';
import { DocumentPageViewer } from '../components/DocumentPageViewer';
import { ExtractionReviewPanel } from '../components/ExtractionReviewPanel';
import { formatCurrency, formatDateTime } from '../utils/formatters';
import { compressImageForUpload } from '../utils/imageCompress';

const STATUS_LABELS: Record<
  DocumentProcessingStatus,
  { label: string; colorClass: string }
> = {
  uploaded: {
    label: 'Uploaded',
    colorClass: 'bg-blue-50 text-blue-800 border-blue-200',
  },
  processing: {
    label: 'Processing...',
    colorClass: 'bg-indigo-50 text-indigo-800 border-indigo-200',
  },
  extraction_completed: {
    label: 'Extraction Completed',
    colorClass: 'bg-teal-50 text-teal-800 border-teal-200',
  },
  review_required: {
    label: 'Review Required',
    colorClass: 'bg-amber-50 text-amber-900 border-amber-300',
  },
  ready_for_confirmation: {
    label: 'Ready for Confirmation',
    colorClass: 'bg-emerald-50 text-emerald-800 border-emerald-300',
  },
  saved: {
    label: 'Saved to Ledger',
    colorClass: 'bg-emerald-100 text-emerald-900 border-emerald-400',
  },
  failed: {
    label: 'Failed',
    colorClass: 'bg-rose-50 text-rose-800 border-rose-300',
  },
};

function createBlankExtractionState(): DocumentExtractionState {
  return {
    document_info: {
      document_type: { value: '', status: 'missing' },
      document_date: { value: '', status: 'missing' },
      fs_number: { value: '', status: 'missing' },
      paper_receipt_number: { value: '', status: 'missing' },
      invoice_number: { value: '', status: 'missing' },
      other_references: { value: '', status: 'missing' },
    },
    customer_info: {
      name: { value: '', status: 'missing' },
      company_name: { value: '', status: 'missing' },
      tin_number: { value: '', status: 'missing' },
      phone: { value: '', status: 'missing' },
      address: { value: '', status: 'missing' },
      other_details: { value: '', status: 'missing' },
    },
    items: [
      {
        line_index: 1,
        description: { value: '', status: 'missing' },
        quantity: { value: '1', status: 'manual' },
        unit: { value: 'pcs', status: 'manual' },
        unit_price: { value: '', status: 'missing' },
        line_total: { value: '', status: 'missing' },
        discount: { value: '', status: 'missing' },
        suggested_products: [],
      },
    ],
    financial_info: {
      subtotal: { value: '', status: 'missing' },
      discount: { value: '0', status: 'manual' },
      vat_rate: { value: '0.15', status: 'manual' },
      vat_amount: { value: '', status: 'missing' },
      grand_total: { value: '', status: 'missing' },
      amount_paid: { value: '', status: 'missing' },
      outstanding_balance: { value: '', status: 'missing' },
      payment_method: { value: '', status: 'missing' },
      amount_in_words: { value: '', status: 'missing' },
    },
    suggested_customers: [],
    selected_customer_id: null,
    is_walk_in: false,
    create_new_customer: false,
    record_payment_confirmed: false,
    payment_method_selected: 'credit',
    payment_reference: '',
    notes: '',
    acknowledged_discrepancies: false,
    discrepancy_acknowledgment_note: '',
    acknowledged_duplicates: false,
  };
}

export const ScanDocumentPage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';

  const [activeTab, setActiveTab] = useState<'scan' | 'history' | 'settings'>('scan');

  // Active scanned document state
  const [doc, setDoc] = useState<ScannedDocumentDetail | null>(null);
  const [reviewState, setReviewState] = useState<DocumentExtractionState | null>(null);
  const [activePageNumber, setActivePageNumber] = useState<number>(1);
  const [highlightBox, setHighlightBox] = useState<{
    bbox: BoundingBox;
    label: string;
  } | null>(null);

  // Busy & modal states
  const [isUploading, setIsUploading] = useState(false);
  const [isProcessingOcr, setIsProcessingOcr] = useState(false);
  const [isTransforming, setIsTransforming] = useState(false);
  const [isSavingReview, setIsSavingReview] = useState(false);
  const [isConfirming, setIsConfirming] = useState(false);
  const [showCameraModal, setShowCameraModal] = useState(false);
  const [showFinalConfirmModal, setShowFinalConfirmModal] = useState(false);
  const [confirmedSale, setConfirmedSale] = useState<SaleDetail | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusToast, setStatusToast] = useState<string | null>(null);

  // History & Settings
  const [historyList, setHistoryList] = useState<ScannedDocumentSummary[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [scanSettings, setScanSettings] = useState<DocumentScanSettings | null>(null);
  const [savingSettings, setSavingSettings] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const mobileCameraInputRef = useRef<HTMLInputElement | null>(null);
  const idempotencyKeyRef = useRef<string>('');

  const showToast = (msg: string) => {
    setStatusToast(msg);
    setTimeout(() => setStatusToast(null), 4500);
  };

  // Load settings on mount
  useEffect(() => {
    documentScanService
      .getSettings()
      .then(setScanSettings)
      .catch(() => {});
  }, []);

  // Load specific document if ?doc=<uuid> is in URL
  const loadDocumentById = useCallback(async (docId: string) => {
    setErrorMessage(null);
    try {
      const loaded = await documentScanService.getDocument(docId);
      setDoc(loaded);
      setReviewState(loaded.active_data || null);
      setActivePageNumber(1);
      setHighlightBox(null);
      setConfirmedSale(null);
      setActiveTab('scan');
    } catch (err: any) {
      setErrorMessage(err?.message || 'Failed to load scanned document.');
    }
  }, []);

  useEffect(() => {
    const docParam = searchParams.get('doc');
    if (docParam && (!doc || doc.id !== docParam)) {
      loadDocumentById(docParam);
    }
  }, [searchParams, loadDocumentById]);

  const fetchHistory = useCallback(async () => {
    setLoadingHistory(true);
    try {
      const res = await documentScanService.listDocuments({ page: 1, page_size: 25 });
      setHistoryList(res.items);
    } catch {
      // ignore
    } finally {
      setLoadingHistory(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === 'history') {
      fetchHistory();
    }
  }, [activeTab, fetchHistory]);

  const validateFilesClientSide = (files: File[]): string | null => {
    const maxMb = scanSettings?.max_file_size_mb || 10;
    const maxBytes = maxMb * 1024 * 1024;
    for (const f of files) {
      if (f.size === 0) {
        return `File "${f.name}" is empty.`;
      }
      if (f.size > maxBytes) {
        return `File "${f.name}" exceeds the ${maxMb} MB maximum file size limit.`;
      }
    }
    return null;
  };

  const handleFilesSelected = async (files: File[], appendToCurrent: boolean = false) => {
    if (!files.length) return;
    setErrorMessage(null);
    const clientErr = validateFilesClientSide(files);
    if (clientErr) {
      setErrorMessage(clientErr);
      return;
    }

    setIsUploading(true);
    try {
      const optimizedFiles = await Promise.all(
        files.map((f) => compressImageForUpload(f, 1600, 0.85))
      );
      const targetId = appendToCurrent && doc && !doc.sale_id ? doc.id : undefined;
      const uploaded = await documentScanService.uploadDocuments(optimizedFiles, targetId);
      setDoc(uploaded);
      if (!appendToCurrent) {
        setReviewState(uploaded.active_data || null);
        setActivePageNumber(1);
        setConfirmedSale(null);
        setSearchParams({ doc: uploaded.id });
      } else {
        setActivePageNumber(uploaded.page_count);
      }
      showToast(
        appendToCurrent
          ? `Added page(s). Document now has ${uploaded.page_count} page(s).`
          : `Uploaded ${uploaded.page_count} page(s) securely.`
      );
    } catch (err: any) {
      setErrorMessage(err?.message || 'Document upload failed.');
    } finally {
      setIsUploading(false);
    }
  };

  const handleRunOcr = async () => {
    if (!doc) return;
    setErrorMessage(null);
    setIsProcessingOcr(true);
    try {
      const processed = await documentScanService.processOcr(doc.id);
      setDoc(processed);
      setReviewState(processed.active_data || null);
      setHighlightBox(null);
      idempotencyKeyRef.current = `scan-confirm-${processed.id}-${Date.now()}`;
      if (processed.status === 'failed') {
        setErrorMessage(processed.error_message || 'OCR processing failed.');
      } else {
        showToast('OCR extraction completed. Please review all fields below.');
      }
    } catch (err: any) {
      setErrorMessage(err?.message || 'OCR extraction failed.');
    } finally {
      setIsProcessingOcr(false);
    }
  };

  const handleRotatePage = async (pageId: string, degrees: number) => {
    if (!doc) return;
    setIsTransforming(true);
    setErrorMessage(null);
    try {
      const updated = await documentScanService.transformPage(doc.id, pageId, {
        rotate_degrees: degrees,
      });
      setDoc(updated);
      showToast('Page rotated.');
    } catch (err: any) {
      setErrorMessage(err?.message || 'Failed to rotate page.');
    } finally {
      setIsTransforming(false);
    }
  };

  const handleCropPage = async (
    pageId: string,
    cropBox: { x: number; y: number; width: number; height: number }
  ) => {
    if (!doc) return;
    setIsTransforming(true);
    setErrorMessage(null);
    try {
      const updated = await documentScanService.transformPage(doc.id, pageId, {
        crop_box: cropBox,
      });
      setDoc(updated);
      showToast('Page cropped.');
    } catch (err: any) {
      setErrorMessage(err?.message || 'Failed to crop page.');
    } finally {
      setIsTransforming(false);
    }
  };

  const handleReplacePage = async (pageId: string, file: File) => {
    if (!doc) return;
    const err = validateFilesClientSide([file]);
    if (err) {
      setErrorMessage(err);
      return;
    }
    setIsTransforming(true);
    setErrorMessage(null);
    try {
      const updated = await documentScanService.replacePage(doc.id, pageId, file);
      setDoc(updated);
      showToast('Page replaced.');
    } catch (e: any) {
      setErrorMessage(e?.message || 'Failed to replace page.');
    } finally {
      setIsTransforming(false);
    }
  };

  const handleDeletePage = async (pageId: string) => {
    if (!doc) return;
    setIsTransforming(true);
    setErrorMessage(null);
    try {
      const updated = await documentScanService.deletePage(doc.id, pageId);
      setDoc(updated);
      setActivePageNumber((p) => Math.min(p, updated.page_count));
      showToast('Page removed.');
    } catch (e: any) {
      setErrorMessage(e?.message || 'Failed to remove page.');
    } finally {
      setIsTransforming(false);
    }
  };

  const handleDiscardDocument = async (targetDocId?: string) => {
    const idToDelete = targetDocId || doc?.id;
    if (!idToDelete) return;
    setErrorMessage(null);
    try {
      await documentScanService.deleteDocument(idToDelete);
      if (doc?.id === idToDelete) {
        setDoc(null);
        setReviewState(null);
        setSearchParams({});
      }
      if (activeTab === 'history') {
        fetchHistory();
      }
      showToast('Unfinalized document removed.');
    } catch (err: any) {
      setErrorMessage(err?.message || 'Unable to delete document.');
    }
  };

  const handleSaveOrValidateReview = async (saveAsDraft: boolean = false) => {
    if (!doc || !reviewState) return;
    setIsSavingReview(true);
    setErrorMessage(null);
    try {
      const updated = await documentScanService.saveReview(
        doc.id,
        reviewState,
        saveAsDraft
      );
      setDoc(updated);
      if (updated.active_data) {
        setReviewState(updated.active_data);
      }
      showToast(
        saveAsDraft
          ? 'Saved as draft. You can resume anytime from Scan History.'
          : 'Validation refreshed.'
      );
    } catch (err: any) {
      setErrorMessage(err?.message || 'Failed to validate review.');
    } finally {
      setIsSavingReview(false);
    }
  };

  const handleOpenConfirmModal = async () => {
    if (!doc || !reviewState) return;
    setIsSavingReview(true);
    setErrorMessage(null);
    try {
      const updated = await documentScanService.saveReview(doc.id, reviewState, false);
      setDoc(updated);
      if (updated.active_data) {
        setReviewState(updated.active_data);
      }
      const val = updated.validation_summary;
      if (val && val.blocking_reasons.length > 0) {
        setErrorMessage('Please resolve required fields: ' + val.blocking_reasons.join(' '));
        return;
      }
      if (val && val.has_unacknowledged_discrepancy) {
        setErrorMessage(
          'Please resolve or explicitly acknowledge the financial discrepancy checkbox before confirming.'
        );
        return;
      }
      if (val && val.has_unacknowledged_duplicates) {
        setErrorMessage(
          'Possible duplicate sales exist. Please inspect them or check the duplicate confirmation box.'
        );
        return;
      }
      if (!idempotencyKeyRef.current) {
        idempotencyKeyRef.current = `scan-confirm-${doc.id}-${Date.now()}`;
      }
      setShowFinalConfirmModal(true);
    } catch (err: any) {
      setErrorMessage(err?.message || 'Validation check failed.');
    } finally {
      setIsSavingReview(false);
    }
  };

  const handleExecuteConfirmSale = async () => {
    if (!doc || !reviewState) return;
    setIsConfirming(true);
    setErrorMessage(null);
    try {
      const sale = await documentScanService.confirmAndCreateSale(
        doc.id,
        reviewState,
        idempotencyKeyRef.current
      );
      setConfirmedSale(sale);
      setShowFinalConfirmModal(false);
      const refreshedDoc = await documentScanService.getDocument(doc.id);
      setDoc(refreshedDoc);
    } catch (err: any) {
      setErrorMessage(err?.message || 'Failed to create sale from scanned document.');
      setShowFinalConfirmModal(false);
    } finally {
      setIsConfirming(false);
    }
  };

  const handleStartManualEntryOnAttachedDoc = () => {
    setErrorMessage(null);
    setReviewState(createBlankExtractionState());
  };

  const handleResetNewScan = () => {
    setDoc(null);
    setReviewState(null);
    setConfirmedSale(null);
    setHighlightBox(null);
    setErrorMessage(null);
    idempotencyKeyRef.current = '';
    setSearchParams({});
  };

  // Determine current 1..5 workflow step for guided stepper
  const currentStep = (() => {
    if (confirmedSale || doc?.status === 'saved') return 5;
    if (isProcessingOcr || doc?.status === 'processing') return 2;
    if (!doc) return 1;
    if (!reviewState && doc.status === 'uploaded') return 1;
    if (doc.status === 'ready_for_confirmation') return 4;
    if (reviewState) return 3;
    return 1;
  })();

  const steps = [
    { num: 1, label: 'Scan or Upload' },
    { num: 2, label: 'OCR Extraction' },
    { num: 3, label: 'Review Fields' },
    { num: 4, label: 'Validate Totals' },
    { num: 5, label: 'Confirm & Save' },
  ];

  return (
    <div className="space-y-6 max-w-7xl mx-auto pb-14">
      {/* Top Header & Mode Tabs */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-3 border-b border-slate-200">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-delgone-navy-800 text-white flex items-center justify-center shadow-sm">
            <ScanLine className="w-5 h-5 text-emerald-400" />
          </div>
          <div>
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-slate-900">
              Scan Document & Auto-Extract
            </h1>
            <p className="text-xs text-slate-500">
              Scan printed sales attachments, fiscal receipts, or PDFs — review before saving
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setActiveTab('scan')}
            className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-bold transition-colors ${
              activeTab === 'scan'
                ? 'bg-delgone-navy-800 text-white shadow-xs'
                : 'bg-white text-slate-700 border border-slate-300 hover:bg-slate-50'
            }`}
          >
            <ScanLine className="w-3.5 h-3.5" />
            Active Scan
          </button>

          <button
            type="button"
            onClick={() => setActiveTab('history')}
            className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-bold transition-colors ${
              activeTab === 'history'
                ? 'bg-delgone-navy-800 text-white shadow-xs'
                : 'bg-white text-slate-700 border border-slate-300 hover:bg-slate-50'
            }`}
          >
            <FolderOpen className="w-3.5 h-3.5" />
            Drafts & History
          </button>

          {isAdmin && (
            <button
              type="button"
              onClick={() => setActiveTab('settings')}
              className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-bold transition-colors ${
                activeTab === 'settings'
                  ? 'bg-purple-900 text-white shadow-xs'
                  : 'bg-white text-purple-800 border border-purple-200 hover:bg-purple-50'
              }`}
            >
              <Settings className="w-3.5 h-3.5" />
              Scan Settings
            </button>
          )}
        </div>
      </div>

      {/* Toast & Error Alerts */}
      {statusToast && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900 text-xs font-semibold flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{statusToast}</span>
        </div>
      )}

      {errorMessage && (
        <div className="p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-900 text-xs flex items-start justify-between gap-3">
          <div className="flex items-start gap-2">
            <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
            <span className="font-medium">{errorMessage}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorMessage(null)}
            className="text-rose-400 hover:text-rose-700"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* TAB 1: ACTIVE SCAN & REVIEW WORKFLOW */}
      {activeTab === 'scan' && (
        <div className="space-y-5">
          {/* Guided 5-Step Progress Bar */}
          <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 sm:gap-4 text-xs">
              {steps.map((st) => {
                const isDone = currentStep > st.num;
                const isActive = currentStep === st.num;
                return (
                  <div key={st.num} className="flex items-center gap-1.5">
                    <span
                      className={`w-6 h-6 rounded-full flex items-center justify-center text-[11px] font-bold ${
                        isDone
                          ? 'bg-emerald-600 text-white'
                          : isActive
                          ? 'bg-delgone-navy-800 text-white ring-2 ring-delgone-navy-200'
                          : 'bg-slate-100 text-slate-500'
                      }`}
                    >
                      {isDone ? '✓' : st.num}
                    </span>
                    <span
                      className={`font-semibold ${
                        isActive
                          ? 'text-slate-900'
                          : isDone
                          ? 'text-emerald-700'
                          : 'text-slate-400'
                      }`}
                    >
                      {st.label}
                    </span>
                  </div>
                );
              })}
            </div>

            {/* Live Status Pill */}
            {doc && (
              <div className="flex items-center gap-2">
                {doc.is_draft && (
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-slate-200 text-slate-800">
                    Draft
                  </span>
                )}
                <span
                  className={`px-2.5 py-1 rounded-full text-xs font-bold border ${
                    STATUS_LABELS[isProcessingOcr ? 'processing' : doc.status]?.colorClass
                  }`}
                >
                  {STATUS_LABELS[isProcessingOcr ? 'processing' : doc.status]?.label}
                </span>
              </div>
            )}
          </div>

          {/* STEP 5 SUCCESS SCREEN */}
          {confirmedSale ? (
            <div className="bg-white rounded-2xl border border-emerald-200 p-8 shadow-sm text-center max-w-2xl mx-auto space-y-5">
              <div className="w-14 h-14 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center mx-auto">
                <CheckCircle2 className="w-8 h-8" />
              </div>
              <div>
                <h2 className="text-xl font-bold text-slate-900">
                  Confirmed Sale Created & Document Attached
                </h2>
                <p className="text-xs text-slate-500 mt-1">
                  The scanned document has been permanently linked to sale{' '}
                  <strong className="font-mono text-slate-800">
                    {confirmedSale.sale_number}
                  </strong>
                  .
                </p>
              </div>

              <div className="bg-slate-50 rounded-xl border border-slate-200 p-4 text-xs space-y-2 text-left max-w-md mx-auto">
                <div className="flex justify-between">
                  <span className="text-slate-500">Sales ID:</span>
                  <span className="font-mono font-bold text-slate-900">
                    {confirmedSale.sale_number}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">FS No.:</span>
                  <span className="font-mono font-bold text-slate-900">
                    {confirmedSale.fs_number}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Subtotal (excl. VAT):</span>
                  <span className="font-mono font-semibold">
                    {formatCurrency(confirmedSale.subtotal)}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">VAT (15%):</span>
                  <span className="font-mono font-semibold">
                    + {formatCurrency(confirmedSale.vat_amount || 0)}
                  </span>
                </div>
                <div className="flex justify-between border-t border-slate-200 pt-2 font-bold text-sm">
                  <span>Grand Total (VAT-Incl.):</span>
                  <span className="font-mono text-delgone-navy-900">
                    {formatCurrency(confirmedSale.grand_total)}
                  </span>
                </div>
              </div>

              <div className="flex flex-wrap justify-center gap-3 pt-2">
                <button
                  type="button"
                  onClick={() => navigate(`/sales/${confirmedSale.id}`)}
                  className="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-xl bg-delgone-navy-800 text-white text-xs font-bold hover:bg-delgone-navy-900"
                >
                  <FileText className="w-4 h-4" />
                  View Sale & Attached Document
                </button>
                <button
                  type="button"
                  onClick={handleResetNewScan}
                  className="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-xl border border-slate-300 bg-white text-slate-800 text-xs font-bold hover:bg-slate-50"
                >
                  <Plus className="w-4 h-4" />
                  Scan Another Document
                </button>
              </div>
            </div>
          ) : !doc ? (
            /* STEP 1: EMPTY UPLOAD / CAMERA DROPZONE */
            <div className="bg-white rounded-2xl border-2 border-dashed border-slate-300 p-6 sm:p-10 text-center space-y-6 shadow-xs">
              <div className="w-16 h-16 rounded-2xl bg-delgone-navy-50 text-delgone-navy-800 flex items-center justify-center mx-auto border border-delgone-navy-100">
                <ScanLine className="w-8 h-8" />
              </div>

              <div className="max-w-lg mx-auto space-y-1.5">
                <h2 className="text-lg font-bold text-slate-900">
                  Scan Printed Sales Document or Upload File
                </h2>
                <p className="text-xs text-slate-500">
                  Capture a Cash/Credit Sales Attachment, fiscal ETR slip, or multi-page invoice.
                  Supports <strong>JPG, JPEG, PNG, and PDF</strong> (up to{' '}
                  {scanSettings?.max_file_size_mb || 10} MB, max{' '}
                  {scanSettings?.max_pages_per_document || 10} pages).
                </p>
              </div>

              {/* Hidden File Inputs */}
              <input
                ref={mobileCameraInputRef}
                type="file"
                accept="image/jpeg,image/png"
                capture="environment"
                className="hidden"
                onChange={(e) => {
                  const files = e.target.files ? Array.from(e.target.files) : [];
                  handleFilesSelected(files, false);
                  e.target.value = '';
                }}
              />
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept="image/jpeg,image/png,application/pdf"
                className="hidden"
                onChange={(e) => {
                  const files = e.target.files ? Array.from(e.target.files) : [];
                  handleFilesSelected(files, false);
                  e.target.value = '';
                }}
              />

              <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-center gap-3 max-w-xl mx-auto">
                <button
                  type="button"
                  disabled={isUploading}
                  onClick={() => mobileCameraInputRef.current?.click()}
                  className="flex-1 inline-flex items-center justify-center gap-2 px-5 py-3.5 rounded-xl bg-delgone-navy-800 hover:bg-delgone-navy-900 text-white text-sm font-bold shadow-md transition-colors disabled:opacity-50"
                >
                  <Camera className="w-4 h-4 text-emerald-400" />
                  Phone Camera Scan
                </button>

                <button
                  type="button"
                  disabled={isUploading}
                  onClick={() => setShowCameraModal(true)}
                  className="flex-1 inline-flex items-center justify-center gap-2 px-5 py-3.5 rounded-xl border border-delgone-navy-300 bg-delgone-navy-50 hover:bg-delgone-navy-100 text-delgone-navy-900 text-sm font-bold transition-colors disabled:opacity-50"
                >
                  <Camera className="w-4 h-4" />
                  Live Web Camera
                </button>

                <button
                  type="button"
                  disabled={isUploading}
                  onClick={() => fileInputRef.current?.click()}
                  className="flex-1 inline-flex items-center justify-center gap-2 px-5 py-3.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 text-sm font-bold shadow-xs transition-colors disabled:opacity-50"
                >
                  {isUploading ? (
                    <RefreshCw className="w-4 h-4 animate-spin" />
                  ) : (
                    <Upload className="w-4 h-4 text-slate-600" />
                  )}
                  {isUploading ? 'Uploading...' : 'Upload Image / PDF'}
                </button>
              </div>

              <div className="pt-2">
                <button
                  type="button"
                  onClick={() => navigate('/sales/new')}
                  className="text-xs font-semibold text-slate-500 hover:text-delgone-navy-800 inline-flex items-center gap-1"
                >
                  <span>Or go to standard Manual Counter Sale Entry</span>
                  <ArrowRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ) : (
            /* ACTIVE DOCUMENT VIEW: LEFT PREVIEW + RIGHT OCR / EXTRACTION REVIEW */
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
              {/* Left Column (5/12): Document Preview, Rotate, Crop, Multi-Page */}
              <div className="lg:col-span-5 lg:sticky lg:top-4 space-y-3">
                <DocumentPageViewer
                  documentId={doc.id}
                  pages={doc.pages}
                  activePageNumber={activePageNumber}
                  onPageChange={setActivePageNumber}
                  highlightBox={highlightBox}
                  editable={doc.status !== 'saved' && !doc.sale_id}
                  isBusy={isTransforming || isProcessingOcr || isUploading}
                  onRotatePage={handleRotatePage}
                  onCropPage={handleCropPage}
                  onReplacePage={handleReplacePage}
                  onDeletePage={handleDeletePage}
                  onAppendPages={(files) => handleFilesSelected(files, true)}
                />

                {/* Pre-OCR / Re-run / Discard Bar */}
                {doc.status !== 'saved' && !doc.sale_id && (
                  <div className="bg-white rounded-xl border border-slate-200 p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={isProcessingOcr || isUploading}
                        onClick={() => setShowCameraModal(true)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 hover:bg-slate-50 font-semibold text-slate-700"
                      >
                        <Camera className="w-3.5 h-3.5" />
                        Snap Extra Page
                      </button>

                      <button
                        type="button"
                        disabled={isProcessingOcr}
                        onClick={handleRunOcr}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-delgone-navy-800 hover:bg-delgone-navy-900 text-white font-bold"
                      >
                        <Sparkles className="w-3.5 h-3.5 text-emerald-400" />
                        {reviewState ? 'Re-Run OCR' : 'Extract Information (OCR)'}
                      </button>
                    </div>

                    <button
                      type="button"
                      disabled={isProcessingOcr}
                      onClick={() => handleDiscardDocument(doc.id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-rose-600 hover:bg-rose-50 font-semibold"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                      Remove
                    </button>
                  </div>
                )}
              </div>

              {/* Right Column (7/12): Processing State / Failure Fallback / Editable Review Panel */}
              <div className="lg:col-span-7 space-y-4">
                {isProcessingOcr ? (
                  <div className="bg-white rounded-2xl border border-slate-200 p-12 text-center space-y-4 shadow-sm">
                    <RefreshCw className="w-10 h-10 animate-spin text-delgone-navy-800 mx-auto" />
                    <div>
                      <h3 className="text-base font-bold text-slate-900">
                        Reading Document & Extracting Fields...
                      </h3>
                      <p className="text-xs text-slate-500 mt-1">
                        Running OCR across {doc.page_count} page(s), matching products and customers,
                        and verifying 15% VAT-inclusive totals.
                      </p>
                    </div>
                  </div>
                ) : doc.status === 'failed' && !reviewState ? (
                  <div className="bg-white rounded-2xl border border-rose-200 p-6 space-y-4 shadow-sm">
                    <div className="flex items-start gap-3 text-rose-900">
                      <AlertCircle className="w-6 h-6 text-rose-600 shrink-0 mt-0.5" />
                      <div>
                        <h3 className="text-base font-bold">
                          Automatic OCR Extraction Could Not Read Document
                        </h3>
                        <p className="text-xs text-rose-700 mt-1">
                          {doc.error_message ||
                            'The image may be too blurry, rotated, or low-contrast to extract reliably.'}
                        </p>
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-2.5 pt-2">
                      <button
                        type="button"
                        onClick={handleRunOcr}
                        className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-delgone-navy-800 hover:bg-delgone-navy-900 text-white text-xs font-bold"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        Retry OCR Extraction
                      </button>

                      <button
                        type="button"
                        onClick={handleStartManualEntryOnAttachedDoc}
                        className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 text-xs font-bold"
                      >
                        <FileText className="w-3.5 h-3.5" />
                        Enter Fields Manually (Keep Document Attached)
                      </button>

                      <button
                        type="button"
                        onClick={() => navigate('/sales/new')}
                        className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-50 text-xs font-semibold"
                      >
                        Go to Standard New Sale
                      </button>
                    </div>
                  </div>
                ) : !reviewState && doc.status === 'uploaded' ? (
                  <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center space-y-4 shadow-sm">
                    <Sparkles className="w-10 h-10 text-delgone-navy-700 mx-auto" />
                    <div className="max-w-md mx-auto">
                      <h3 className="text-base font-bold text-slate-900">
                        Document Ready for Extraction ({doc.page_count} page
                        {doc.page_count > 1 ? 's' : ''})
                      </h3>
                      <p className="text-xs text-slate-500 mt-1">
                        Preview your scan on the left. Rotate, crop, or add additional pages if needed,
                        then click below to extract customer, product, and VAT details automatically.
                      </p>
                    </div>
                    <div className="flex flex-wrap justify-center gap-3 pt-2">
                      <button
                        type="button"
                        onClick={handleRunOcr}
                        className="inline-flex items-center gap-2 px-6 py-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-bold shadow-md"
                      >
                        <Sparkles className="w-4 h-4" />
                        Run Automatic Extraction
                      </button>
                      <button
                        type="button"
                        onClick={handleStartManualEntryOnAttachedDoc}
                        className="inline-flex items-center gap-1.5 px-4 py-3 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-xs font-semibold"
                      >
                        Enter Manually Alongside Scan
                      </button>
                    </div>
                  </div>
                ) : reviewState ? (
                  <ExtractionReviewPanel
                    state={reviewState}
                    validation={doc.validation_summary}
                    onChange={setReviewState}
                    onHighlightField={(bbox, label) =>
                      setHighlightBox(bbox ? { bbox, label } : null)
                    }
                    onRevalidate={handleSaveOrValidateReview}
                    onConfirmSale={handleOpenConfirmModal}
                    isSavingDraft={isSavingReview}
                    isConfirming={isConfirming}
                    readOnly={doc.status === 'saved' || Boolean(doc.sale_id)}
                  />
                ) : null}
              </div>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: SAVED DRAFTS & SCAN HISTORY */}
      {activeTab === 'history' && (
        <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                {isAdmin
                  ? 'All Scanned Documents & Drafts (Admin View)'
                  : 'My Scanned Documents & Saved Drafts'}
              </h2>
              <p className="text-xs text-slate-500">
                Resume drafts or inspect finalized sale document attachments
              </p>
            </div>
            <button
              type="button"
              onClick={fetchHistory}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loadingHistory ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>

          {historyList.length === 0 ? (
            <div className="p-10 text-center text-xs text-slate-400">
              No scanned documents or drafts recorded yet.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="bg-slate-50 border-y border-slate-200 text-slate-600 font-semibold uppercase">
                    <th className="py-2.5 px-4">Uploaded</th>
                    <th className="py-2.5 px-4">Status</th>
                    <th className="py-2.5 px-4">Pages</th>
                    <th className="py-2.5 px-4">FS No.</th>
                    <th className="py-2.5 px-4">Customer</th>
                    <th className="py-2.5 px-4 text-right">Calc Total</th>
                    {isAdmin && <th className="py-2.5 px-4">Uploaded By</th>}
                    <th className="py-2.5 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {historyList.map((item) => (
                    <tr key={item.id} className="hover:bg-slate-50/70">
                      <td className="py-3 px-4 text-slate-600">
                        {formatDateTime(item.created_at)}
                      </td>
                      <td className="py-3 px-4">
                        <span
                          className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-bold border ${
                            STATUS_LABELS[item.status]?.colorClass
                          }`}
                        >
                          {item.is_draft ? 'Draft • ' : ''}
                          {STATUS_LABELS[item.status]?.label || item.status}
                        </span>
                      </td>
                      <td className="py-3 px-4 font-mono">{item.page_count}</td>
                      <td className="py-3 px-4 font-mono font-semibold text-slate-800">
                        {item.fs_number || '—'}
                      </td>
                      <td className="py-3 px-4 text-slate-800">
                        {item.customer_name || '—'}
                      </td>
                      <td className="py-3 px-4 text-right font-mono font-bold">
                        {item.grand_total ? formatCurrency(item.grand_total) : '—'}
                      </td>
                      {isAdmin && (
                        <td className="py-3 px-4 text-slate-600">{item.uploaded_by_name}</td>
                      )}
                      <td className="py-3 px-4 text-right space-x-2">
                        {item.sale_id ? (
                          <button
                            type="button"
                            onClick={() => navigate(`/sales/${item.sale_id}`)}
                            className="px-2.5 py-1 rounded bg-emerald-50 text-emerald-800 border border-emerald-200 font-bold hover:bg-emerald-100"
                          >
                            Sale {item.sale_number}
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              onClick={() => {
                                setSearchParams({ doc: item.id });
                                loadDocumentById(item.id);
                              }}
                              className="px-2.5 py-1 rounded bg-delgone-navy-800 text-white font-bold hover:bg-delgone-navy-900"
                            >
                              Resume Review
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDiscardDocument(item.id)}
                              className="px-2 py-1 rounded text-rose-600 hover:bg-rose-50 font-semibold"
                            >
                              Delete
                            </button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 3: ADMINISTRATOR DOCUMENT SETTINGS & RETENTION */}
      {activeTab === 'settings' && isAdmin && scanSettings && (
        <div className="bg-white rounded-xl border border-slate-200 p-6 shadow-sm max-w-2xl space-y-5 text-xs">
          <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
            <Shield className="w-4 h-4 text-purple-700" />
            <h2 className="text-sm font-bold text-slate-900 uppercase tracking-wide">
              Administrator Document Scanning & Retention Controls
            </h2>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                Max Upload File Size (MB)
              </label>
              <input
                type="number"
                min={1}
                max={25}
                value={scanSettings.max_file_size_mb}
                onChange={(e) =>
                  setScanSettings({
                    ...scanSettings,
                    max_file_size_mb: parseInt(e.target.value || '10', 10),
                  })
                }
                className="w-full px-3 py-2 rounded-lg border border-slate-300 font-mono"
              />
            </div>

            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                Max Pages per Document
              </label>
              <input
                type="number"
                min={1}
                max={25}
                value={scanSettings.max_pages_per_document}
                onChange={(e) =>
                  setScanSettings({
                    ...scanSettings,
                    max_pages_per_document: parseInt(e.target.value || '10', 10),
                  })
                }
                className="w-full px-3 py-2 rounded-lg border border-slate-300 font-mono"
              />
            </div>

            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                High Confidence Threshold (0.50–0.99)
              </label>
              <input
                type="number"
                step="0.01"
                min={0.5}
                max={0.99}
                value={scanSettings.high_confidence_threshold}
                onChange={(e) =>
                  setScanSettings({
                    ...scanSettings,
                    high_confidence_threshold: e.target.value,
                  })
                }
                className="w-full px-3 py-2 rounded-lg border border-slate-300 font-mono"
              />
            </div>

            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                Unfinalized Upload Retention (Days)
              </label>
              <input
                type="number"
                min={1}
                max={365}
                value={scanSettings.unfinalized_retention_days}
                onChange={(e) =>
                  setScanSettings({
                    ...scanSettings,
                    unfinalized_retention_days: parseInt(e.target.value || '30', 10),
                  })
                }
                className="w-full px-3 py-2 rounded-lg border border-slate-300 font-mono"
              />
            </div>

            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                Active Modular OCR Provider
              </label>
              <select
                value={scanSettings.active_ocr_provider}
                onChange={(e) =>
                  setScanSettings({
                    ...scanSettings,
                    active_ocr_provider: e.target.value as 'rapidocr' | 'tesseract',
                  })
                }
                className="w-full px-3 py-2 rounded-lg border border-slate-300 bg-white"
              >
                <option value="rapidocr">RapidOCR (PaddleOCR ONNX — Built-in)</option>
                <option value="tesseract">Tesseract OCR (Requires system binary)</option>
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-slate-100">
            <button
              type="button"
              disabled={savingSettings}
              onClick={async () => {
                setSavingSettings(true);
                setErrorMessage(null);
                try {
                  const res = await documentScanService.updateSettings(scanSettings);
                  setScanSettings(res);
                  showToast('Document scanning settings updated.');
                } catch (err: any) {
                  setErrorMessage(err?.message || 'Failed to update settings.');
                } finally {
                  setSavingSettings(false);
                }
              }}
              className="px-4 py-2.5 rounded-xl bg-delgone-navy-800 hover:bg-delgone-navy-900 text-white font-bold"
            >
              {savingSettings ? 'Saving...' : 'Save Settings'}
            </button>

            <button
              type="button"
              onClick={async () => {
                try {
                  const res = await documentScanService.purgeExpiredDocuments();
                  showToast(res.message);
                } catch (err: any) {
                  setErrorMessage(err?.message || 'Retention cleanup failed.');
                }
              }}
              className="px-4 py-2.5 rounded-xl border border-rose-300 bg-rose-50 hover:bg-rose-100 text-rose-800 font-bold"
            >
              Purge Expired Unfinalized Uploads
            </button>
          </div>

          <p className="text-[11px] text-slate-500">
            Note: Documents attached to finalized sales records are permanently protected from deletion to preserve financial audit history.
          </p>
        </div>
      )}

      {/* Live Camera Modal */}
      {showCameraModal && (
        <CameraCaptureModal
          onCapture={(file) => {
            setShowCameraModal(false);
            handleFilesSelected([file], Boolean(doc && !doc.sale_id));
          }}
          onClose={() => setShowCameraModal(false)}
        />
      )}

      {/* Final Confirmation Modal */}
      {showFinalConfirmModal && doc && reviewState && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div className="bg-white rounded-2xl max-w-md w-full p-6 shadow-2xl space-y-4 text-xs">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h3 className="font-bold text-slate-900 text-base flex items-center gap-2">
                <CheckCircle2 className="w-5 h-5 text-emerald-600" />
                Confirm & Create Ledger Sale
              </h3>
              <button
                type="button"
                onClick={() => setShowFinalConfirmModal(false)}
                className="text-slate-400 hover:text-slate-600"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
              <div className="flex justify-between">
                <span className="text-slate-500">FS No.:</span>
                <span className="font-mono font-bold text-slate-900">
                  {reviewState.document_info.fs_number.value}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Buyer TIN:</span>
                <span className="font-mono font-bold text-slate-900">
                  {reviewState.customer_info.tin_number.value}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Customer:</span>
                <span className="font-semibold text-slate-900">
                  {reviewState.is_walk_in
                    ? 'Walk-in Customer'
                    : reviewState.customer_info.name.value || 'Selected Customer'}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Product Lines:</span>
                <span className="font-semibold">{reviewState.items.length} item(s)</span>
              </div>
              <div className="flex justify-between border-t border-slate-200 pt-2">
                <span className="text-slate-600">Subtotal (excl. VAT):</span>
                <span className="font-mono font-bold">
                  {formatCurrency(doc.validation_summary?.calculated_subtotal_excl_vat || 0)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-600">VAT (15%):</span>
                <span className="font-mono font-bold">
                  + {formatCurrency(doc.validation_summary?.calculated_vat_amount || 0)}
                </span>
              </div>
              <div className="flex justify-between border-t border-slate-200 pt-2 font-bold text-sm text-slate-900">
                <span>Grand Total (VAT-Incl.):</span>
                <span className="font-mono font-black text-delgone-navy-900">
                  {formatCurrency(doc.validation_summary?.calculated_grand_total || 0)}
                </span>
              </div>
              <div className="flex justify-between text-emerald-700 font-semibold">
                <span>Confirmed Payment Now:</span>
                <span className="font-mono">
                  {formatCurrency(doc.validation_summary?.calculated_amount_paid || 0)}
                </span>
              </div>
            </div>

            <p className="text-[11px] text-slate-500">
              A sequential Sales ID will be generated and the {doc.page_count}-page scanned document will be attached permanently.
            </p>

            <div className="flex justify-end gap-2.5 pt-1">
              <button
                type="button"
                disabled={isConfirming}
                onClick={() => setShowFinalConfirmModal(false)}
                className="px-4 py-2 rounded-lg border border-slate-300 bg-white text-slate-700 font-semibold"
              >
                Go Back
              </button>
              <button
                type="button"
                disabled={isConfirming}
                onClick={handleExecuteConfirmSale}
                className="px-5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold inline-flex items-center gap-1.5"
              >
                {isConfirming && <RefreshCw className="w-3.5 h-3.5 animate-spin" />}
                {isConfirming ? 'Saving...' : 'Confirm & Create Sale'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default ScanDocumentPage;
