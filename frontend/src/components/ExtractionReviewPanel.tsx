import React, { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  Plus,
  Trash2,
  UserCheck,
  UserPlus,
  Users,
  Search,
  Save,
  Calculator,
  Copy,
  ExternalLink,
  RefreshCw,
  Tag,
} from 'lucide-react';
import {
  BoundingBox,
  DocumentExtractionState,
  DocumentValidationSummary,
  ExtractedField,
  ExtractedProductLine,
  FieldConfidenceStatus,
} from '../types/documentScan';
import { Customer, Product } from '../types/sale';
import { saleService } from '../services/saleService';
import { formatCurrency } from '../utils/formatters';

interface ExtractionReviewPanelProps {
  state: DocumentExtractionState;
  validation?: DocumentValidationSummary | null;
  onChange: (updated: DocumentExtractionState) => void;
  onHighlightField: (bbox: BoundingBox | null | undefined, label: string) => void;
  onRevalidate: (saveAsDraft?: boolean) => Promise<void>;
  onConfirmSale: () => Promise<void>;
  isSavingDraft: boolean;
  isConfirming: boolean;
  readOnly?: boolean;
}

const ConfidenceBadge: React.FC<{
  status: FieldConfidenceStatus;
  confidence?: number | null;
  required?: boolean;
}> = ({ status, confidence, required }) => {
  const pct =
    typeof confidence === 'number' ? ` (${Math.round(confidence * 100)}%)` : '';

  if (status === 'high') {
    return (
      <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
        High{pct}
      </span>
    );
  }
  if (status === 'manual') {
    return (
      <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold bg-blue-50 text-blue-700 border border-blue-200">
        Verified
      </span>
    );
  }
  if (status === 'low') {
    return (
      <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-50 text-amber-800 border border-amber-300">
        Low Confidence{pct}
      </span>
    );
  }
  if (status === 'unreadable') {
    return (
      <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-bold bg-rose-50 text-rose-700 border border-rose-300">
        Unreadable
      </span>
    );
  }
  if (status === 'invalid') {
    return (
      <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-bold bg-rose-50 text-rose-700 border border-rose-300">
        Needs Fix
      </span>
    );
  }
  return (
    <span
      className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium border ${
        required
          ? 'bg-amber-50 text-amber-800 border-amber-300'
          : 'bg-slate-100 text-slate-500 border-slate-200'
      }`}
    >
      {required ? 'Required — Missing' : 'Not on Document'}
    </span>
  );
};

function fieldBorderClass(status: FieldConfidenceStatus, isAttention: boolean): string {
  if (status === 'unreadable' || status === 'invalid') {
    return 'border-rose-400 bg-rose-50/40 focus:ring-rose-500';
  }
  if (status === 'low' || isAttention) {
    return 'border-amber-400 bg-amber-50/30 focus:ring-amber-500';
  }
  if (status === 'high') {
    return 'border-emerald-300 bg-white focus:ring-delgone-navy-600';
  }
  return 'border-slate-300 bg-white focus:ring-delgone-navy-600';
}

export const ExtractionReviewPanel: React.FC<ExtractionReviewPanelProps> = ({
  state,
  validation,
  onChange,
  onHighlightField,
  onRevalidate,
  onConfirmSale,
  isSavingDraft,
  isConfirming,
  readOnly = false,
}) => {
  const [customerQuery, setCustomerQuery] = useState('');
  const [customerResults, setCustomerResults] = useState<Customer[]>([]);
  const [searchingCust, setSearchingCust] = useState(false);

  const [catalogRowIdx, setCatalogRowIdx] = useState<number | null>(null);
  const [catalogQuery, setCatalogQuery] = useState('');
  const [catalogResults, setCatalogResults] = useState<Product[]>([]);

  const attentionSet = useMemo(
    () => new Set(validation?.attention_fields || []),
    [validation?.attention_fields]
  );

  // Live VAT-inclusive arithmetic preview (mirrors backend Decimal logic)
  const liveTotals = useMemo(() => {
    const grossInclusive = state.items.reduce((sum, item) => {
      const q = parseFloat(String(item.quantity.value ?? 0)) || 0;
      const p = parseFloat(String(item.unit_price.value ?? 0)) || 0;
      const d = parseFloat(String(item.discount.value ?? 0)) || 0;
      return sum + Math.round((q * p - d) * 100) / 100;
    }, 0);
    const saleDisc = parseFloat(String(state.financial_info.discount.value ?? 0)) || 0;
    const grandTotal = Math.max(0, Math.round((grossInclusive - saleDisc) * 100) / 100);
    const subtotalExclVat = Math.round((grandTotal / 1.15) * 100) / 100;
    const vatAmount = Math.round((grandTotal - subtotalExclVat) * 100) / 100;
    const paid =
      state.record_payment_confirmed && state.payment_method_selected !== 'credit'
        ? parseFloat(String(state.financial_info.amount_paid.value ?? 0)) || 0
        : 0;
    const balance = Math.max(0, Math.round((grandTotal - paid) * 100) / 100);
    return { grossInclusive, saleDisc, grandTotal, subtotalExclVat, vatAmount, paid, balance };
  }, [state]);

  const updateDocField = (key: keyof DocumentExtractionState['document_info'], val: string) => {
    const prevField = state.document_info[key];
    onChange({
      ...state,
      document_info: {
        ...state.document_info,
        [key]: {
          ...prevField,
          value: val,
          status: val.trim() ? 'manual' : 'missing',
        },
      },
    });
  };

  const updateCustField = (key: keyof DocumentExtractionState['customer_info'], val: string) => {
    const prevField = state.customer_info[key];
    onChange({
      ...state,
      customer_info: {
        ...state.customer_info,
        [key]: {
          ...prevField,
          value: val,
          status: val.trim() ? 'manual' : 'missing',
        },
      },
    });
  };

  const updateFinField = (key: keyof DocumentExtractionState['financial_info'], val: string) => {
    if (key === 'vat_pricing_warning') return;
    const prevField = state.financial_info[key] as ExtractedField;
    onChange({
      ...state,
      acknowledged_discrepancies: false,
      financial_info: {
        ...state.financial_info,
        [key]: {
          ...prevField,
          value: val,
          status: val.trim() ? 'manual' : 'missing',
        },
      },
    });
  };

  const updateItemField = (
    idx: number,
    key: 'description' | 'quantity' | 'unit' | 'unit_price' | 'line_total' | 'discount',
    val: string
  ) => {
    const updatedItems = state.items.map((it, i) => {
      if (i !== idx) return it;
      const prevFld = it[key];
      return {
        ...it,
        [key]: {
          ...prevFld,
          value: val,
          status: String(val).trim() ? 'manual' : 'missing',
        },
      };
    });
    onChange({
      ...state,
      acknowledged_discrepancies: false,
      items: updatedItems,
    });
  };

  const addProductLine = () => {
    const newLine: ExtractedProductLine = {
      line_index: state.items.length + 1,
      description: { value: '', status: 'missing' },
      original_extracted_description: null,
      quantity: { value: '1', status: 'manual' },
      unit: { value: 'pcs', status: 'manual' },
      unit_price: { value: '', status: 'missing' },
      line_total: { value: '', status: 'missing' },
      discount: { value: '', status: 'missing' },
      matched_product_id: null,
      suggested_products: [],
    };
    onChange({ ...state, items: [...state.items, newLine] });
  };

  const removeProductLine = (idx: number) => {
    const next = state.items
      .filter((_, i) => i !== idx)
      .map((it, i) => ({ ...it, line_index: i + 1 }));
    onChange({ ...state, items: next });
  };

  const selectSuggestedCustomer = (cust: {
    customer_id?: string;
    id?: string;
    name: string;
    company_name?: string | null;
    tin_number?: string | null;
    phone?: string | null;
    address?: string | null;
  }) => {
    const cid = cust.customer_id || cust.id || null;
    onChange({
      ...state,
      selected_customer_id: cid,
      is_walk_in: false,
      create_new_customer: false,
      customer_info: {
        ...state.customer_info,
        name: { ...state.customer_info.name, value: cust.name, status: 'manual' },
        company_name: cust.company_name
          ? { ...state.customer_info.company_name, value: cust.company_name, status: 'manual' }
          : state.customer_info.company_name,
        tin_number: cust.tin_number
          ? { ...state.customer_info.tin_number, value: cust.tin_number, status: 'manual' }
          : state.customer_info.tin_number,
        phone: cust.phone
          ? { ...state.customer_info.phone, value: cust.phone, status: 'manual' }
          : state.customer_info.phone,
        address: cust.address
          ? { ...state.customer_info.address, value: cust.address, status: 'manual' }
          : state.customer_info.address,
      },
    });
    setCustomerResults([]);
    setCustomerQuery('');
  };

  const handleCustomerDirectorySearch = async (q: string) => {
    setCustomerQuery(q);
    if (!q.trim()) {
      setCustomerResults([]);
      return;
    }
    setSearchingCust(true);
    try {
      const res = await saleService.searchCustomers(q.trim());
      setCustomerResults(res);
    } catch {
      setCustomerResults([]);
    } finally {
      setSearchingCust(false);
    }
  };

  const handleCatalogSearch = async (idx: number, q: string) => {
    setCatalogRowIdx(idx);
    setCatalogQuery(q);
    try {
      const res = await saleService.searchProducts(q);
      setCatalogResults(res);
    } catch {
      setCatalogResults([]);
    }
  };

  const linkCatalogProduct = (rowIdx: number, prod: { product_id?: string; id?: string; name: string; unit: string }) => {
    const pid = prod.product_id || prod.id || null;
    const updatedItems = state.items.map((it, i) => {
      if (i !== rowIdx) return it;
      return {
        ...it,
        matched_product_id: pid,
        unit: { ...it.unit, value: prod.unit, status: 'manual' as FieldConfidenceStatus },
      };
    });
    onChange({ ...state, items: updatedItems });
    setCatalogRowIdx(null);
  };

  // Helper for ERP documents that print pre-VAT unit prices in the table
  const handleConvertLinesToVatInclusive = () => {
    const updatedItems = state.items.map((it) => {
      const q = parseFloat(String(it.quantity.value ?? 0)) || 0;
      const p = parseFloat(String(it.unit_price.value ?? 0)) || 0;
      const inclPrice = Math.round(p * 1.15 * 100) / 100;
      const inclTotal = Math.round(q * inclPrice * 100) / 100;
      return {
        ...it,
        unit_price: {
          ...it.unit_price,
          value: inclPrice.toFixed(2),
          status: 'manual' as FieldConfidenceStatus,
        },
        line_total: {
          ...it.line_total,
          value: inclTotal.toFixed(2),
          status: 'manual' as FieldConfidenceStatus,
        },
      };
    });
    onChange({
      ...state,
      items: updatedItems,
      financial_info: {
        ...state.financial_info,
        vat_pricing_warning: null,
      },
    });
  };

  const hasVatExclTableDiscrepancy =
    Boolean(state.financial_info.vat_pricing_warning) ||
    Boolean(validation?.discrepancies.some((d) => d.code === 'VAT_EXCLUSIVE_TABLE_PRICES'));

  return (
    <div className="space-y-5">
      {/* Top Attention & Validation Banner */}
      {validation && (validation.attention_fields.length > 0 || validation.blocking_reasons.length > 0) && (
        <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-300 text-amber-950 text-xs space-y-1.5">
          <div className="flex items-center gap-2 font-bold">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
            <span>
              Review Required — {validation.attention_fields.length} field(s) flagged for employee verification
            </span>
          </div>
          {validation.blocking_reasons.length > 0 && (
            <ul className="list-disc list-inside space-y-0.5 text-[11px] text-amber-900 pl-1">
              {validation.blocking_reasons.map((reason, i) => (
                <li key={i}>{reason}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Duplicate Document / Duplicate Sale Warning */}
      {validation && validation.duplicate_candidates.length > 0 && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-300 text-rose-950 text-xs space-y-3">
          <div className="flex items-start gap-2.5">
            <Copy className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
            <div>
              <h4 className="font-bold text-rose-900">
                Possible Duplicate Transaction Detected ({validation.duplicate_candidates.length})
              </h4>
              <p className="text-[11px] text-rose-800 mt-0.5">
                Existing sales records share references or details with this scanned document. Inspect before proceeding.
              </p>
            </div>
          </div>

          <div className="space-y-2">
            {validation.duplicate_candidates.map((dup) => (
              <div
                key={dup.sale_id}
                className="p-2.5 rounded-lg bg-white border border-rose-200 flex flex-col sm:flex-row sm:items-center justify-between gap-2"
              >
                <div>
                  <div className="flex flex-wrap items-center gap-2 font-bold text-slate-900">
                    <span className="font-mono text-delgone-navy-800">{dup.sale_number}</span>
                    {dup.fs_number && (
                      <span className="text-[11px] font-mono bg-slate-100 px-1.5 py-0.5 rounded">
                        FS: {dup.fs_number}
                      </span>
                    )}
                    <span className="font-mono text-emerald-700">
                      {formatCurrency(dup.grand_total)}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-600 mt-0.5">
                    {dup.customer_name || 'Walk-in'} • {dup.match_reasons.join(' • ')}
                  </p>
                </div>
                <a
                  href={`/sales/${dup.sale_id}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-slate-50 hover:bg-slate-100 text-slate-800 font-semibold text-[11px] shrink-0"
                >
                  <ExternalLink className="w-3 h-3" />
                  Inspect Existing Sale
                </a>
              </div>
            ))}
          </div>

          {!readOnly && (
            <label className="flex items-start gap-2 pt-1 cursor-pointer font-semibold text-rose-900">
              <input
                type="checkbox"
                checked={state.acknowledged_duplicates}
                onChange={(e) =>
                  onChange({ ...state, acknowledged_duplicates: e.target.checked })
                }
                className="mt-0.5 rounded border-rose-400 text-rose-600 focus:ring-rose-500"
              />
              <span>
                I have inspected the existing record(s) above and confirm this scan is a distinct transaction, not a duplicate.
              </span>
            </label>
          )}
        </div>
      )}

      {/* Section 1: Document References */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex items-center justify-between border-b border-slate-100 pb-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
            1. Document References
          </h3>
          <span className="text-[10px] text-slate-400">
            Click any field to highlight on document
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
          {/* FS No. */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">FS No. (Fiscal Ref) *</label>
              <ConfidenceBadge
                status={state.document_info.fs_number.status}
                confidence={state.document_info.fs_number.confidence}
                required
              />
            </div>
            <div className="relative">
              <input
                type="text"
                disabled={readOnly}
                value={state.document_info.fs_number.value ?? ''}
                onFocus={() =>
                  onHighlightField(state.document_info.fs_number.bbox, 'FS No.')
                }
                onChange={(e) => updateDocField('fs_number', e.target.value)}
                placeholder="e.g. 00009067"
                className={`w-full px-3 py-2 rounded-lg border font-mono text-xs focus:outline-none focus:ring-1 ${fieldBorderClass(
                  state.document_info.fs_number.status,
                  attentionSet.has('document_info.fs_number')
                )}`}
              />
              {state.document_info.fs_number.bbox && (
                <button
                  type="button"
                  onClick={() =>
                    onHighlightField(state.document_info.fs_number.bbox, 'FS No.')
                  }
                  className="absolute right-2.5 top-2 text-slate-400 hover:text-emerald-600"
                  title="Locate FS No. on document"
                >
                  <Eye className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          </div>

          {/* Paper Receipt / Reference Number */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Paper Receipt / Ref #</label>
              <ConfidenceBadge
                status={state.document_info.paper_receipt_number.status}
                confidence={state.document_info.paper_receipt_number.confidence}
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.document_info.paper_receipt_number.value ?? ''}
              onFocus={() =>
                onHighlightField(
                  state.document_info.paper_receipt_number.bbox,
                  'Paper Receipt / Ref'
                )
              }
              onChange={(e) => updateDocField('paper_receipt_number', e.target.value)}
              placeholder="e.g. CSI-ST1-01-0013218"
              className={`w-full px-3 py-2 rounded-lg border font-mono text-xs focus:outline-none focus:ring-1 ${fieldBorderClass(
                state.document_info.paper_receipt_number.status,
                false
              )}`}
            />
          </div>

          {/* Document Type */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Document Type</label>
              <ConfidenceBadge
                status={state.document_info.document_type.status}
                confidence={state.document_info.document_type.confidence}
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.document_info.document_type.value ?? ''}
              onFocus={() =>
                onHighlightField(state.document_info.document_type.bbox, 'Document Type')
              }
              onChange={(e) => updateDocField('document_type', e.target.value)}
              placeholder="e.g. Cash Sales Attachment"
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-delgone-navy-600"
            />
          </div>

          {/* Document Date */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Document Date</label>
              <ConfidenceBadge
                status={state.document_info.document_date.status}
                confidence={state.document_info.document_date.confidence}
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.document_info.document_date.value ?? ''}
              onFocus={() =>
                onHighlightField(state.document_info.document_date.bbox, 'Document Date')
              }
              onChange={(e) => updateDocField('document_date', e.target.value)}
              placeholder="YYYY-MM-DD"
              className={`w-full px-3 py-2 rounded-lg border font-mono text-xs focus:outline-none focus:ring-1 ${fieldBorderClass(
                state.document_info.document_date.status,
                attentionSet.has('document_info.document_date')
              )}`}
            />
          </div>
        </div>
      </div>

      {/* Section 2: Customer Information & Directory Matching */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
            2. Customer & Buyer TIN Matching
          </h3>

          {!readOnly && (
            <div className="inline-flex rounded-lg border border-slate-300 overflow-hidden text-[11px] font-semibold">
              <button
                type="button"
                onClick={() =>
                  onChange({
                    ...state,
                    is_walk_in: false,
                    create_new_customer: false,
                  })
                }
                className={`px-2.5 py-1 flex items-center gap-1 ${
                  !state.is_walk_in && !state.create_new_customer
                    ? 'bg-delgone-navy-800 text-white'
                    : 'bg-white text-slate-700 hover:bg-slate-50'
                }`}
              >
                <UserCheck className="w-3 h-3" />
                Existing Customer
              </button>
              <button
                type="button"
                onClick={() =>
                  onChange({
                    ...state,
                    selected_customer_id: null,
                    is_walk_in: false,
                    create_new_customer: true,
                  })
                }
                className={`px-2.5 py-1 flex items-center gap-1 border-l border-slate-300 ${
                  state.create_new_customer
                    ? 'bg-emerald-700 text-white'
                    : 'bg-white text-slate-700 hover:bg-slate-50'
                }`}
              >
                <UserPlus className="w-3 h-3" />
                Create New
              </button>
              <button
                type="button"
                onClick={() =>
                  onChange({
                    ...state,
                    selected_customer_id: null,
                    create_new_customer: false,
                    is_walk_in: true,
                  })
                }
                className={`px-2.5 py-1 flex items-center gap-1 border-l border-slate-300 ${
                  state.is_walk_in
                    ? 'bg-slate-700 text-white'
                    : 'bg-white text-slate-700 hover:bg-slate-50'
                }`}
              >
                <Users className="w-3 h-3" />
                Walk-in
              </button>
            </div>
          )}
        </div>

        {/* Suggested Customer Matches from Database */}
        {!readOnly && state.suggested_customers.length > 0 && (
          <div className="p-3 rounded-lg bg-blue-50/70 border border-blue-200 space-y-2 text-xs">
            <p className="font-bold text-blue-950 text-[11px]">
              Suggested Existing Customers ({state.suggested_customers.length}) — Select if matching:
            </p>
            <div className="space-y-1.5">
              {state.suggested_customers.map((sug) => {
                const isSelected = state.selected_customer_id === sug.customer_id;
                return (
                  <div
                    key={sug.customer_id}
                    className={`p-2 rounded-lg border flex flex-col sm:flex-row sm:items-center justify-between gap-2 ${
                      isSelected
                        ? 'bg-emerald-50 border-emerald-400'
                        : 'bg-white border-blue-200'
                    }`}
                  >
                    <div>
                      <div className="font-bold text-slate-900">
                        {sug.name}{' '}
                        {sug.company_name && (
                          <span className="text-slate-500 font-normal">
                            ({sug.company_name})
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-600">
                        {sug.tin_number && `TIN: ${sug.tin_number} • `}
                        {sug.phone && `${sug.phone} • `}
                        <span className="text-blue-700 font-medium">
                          {sug.match_reasons.join(', ')}
                        </span>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => selectSuggestedCustomer(sug)}
                      className={`px-3 py-1 rounded-md text-[11px] font-bold shrink-0 ${
                        isSelected
                          ? 'bg-emerald-700 text-white'
                          : 'bg-delgone-navy-800 text-white hover:bg-delgone-navy-900'
                      }`}
                    >
                      {isSelected ? 'Selected ✓' : 'Select Customer'}
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Directory Search for Existing Customer */}
        {!readOnly && !state.is_walk_in && !state.create_new_customer && (
          <div className="relative text-xs">
            <Search className="w-3.5 h-3.5 absolute left-3 top-2.5 text-slate-400" />
            <input
              type="text"
              value={customerQuery}
              onChange={(e) => handleCustomerDirectorySearch(e.target.value)}
              placeholder="Search existing customer directory by name, company, TIN, or phone..."
              className="w-full pl-8 pr-3 py-2 rounded-lg border border-slate-300 focus:outline-none focus:ring-1 focus:ring-delgone-navy-600"
            />
            {searchingCust && (
              <RefreshCw className="w-3.5 h-3.5 animate-spin absolute right-3 top-2.5 text-slate-400" />
            )}
            {customerResults.length > 0 && (
              <div className="mt-1 border border-slate-200 rounded-lg bg-white shadow-lg max-h-44 overflow-y-auto divide-y divide-slate-100">
                {customerResults.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => selectSuggestedCustomer(c)}
                    className="w-full text-left px-3 py-2 hover:bg-slate-50 flex items-center justify-between"
                  >
                    <div>
                      <span className="font-bold text-slate-900">{c.name}</span>
                      {c.company_name && (
                        <span className="text-slate-500 ml-1">({c.company_name})</span>
                      )}
                      <span className="block text-[10px] text-slate-500 font-mono">
                        TIN: {c.tin_number || 'N/A'} • {c.phone || 'No phone'}
                      </span>
                    </div>
                    <span className="text-[11px] font-semibold text-delgone-navy-800">
                      Choose
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
          {/* Customer Name */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Customer Name</label>
              <ConfidenceBadge
                status={state.customer_info.name.status}
                confidence={state.customer_info.name.confidence}
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.customer_info.name.value ?? ''}
              onFocus={() =>
                onHighlightField(state.customer_info.name.bbox, 'Customer Name')
              }
              onChange={(e) => updateCustField('name', e.target.value)}
              placeholder="Customer full name"
              className={`w-full px-3 py-2 rounded-lg border text-xs focus:outline-none focus:ring-1 ${fieldBorderClass(
                state.customer_info.name.status,
                attentionSet.has('customer_info.name')
              )}`}
            />
          </div>

          {/* Buyer TIN */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Buyer TIN (10 digits) *</label>
              <ConfidenceBadge
                status={state.customer_info.tin_number.status}
                confidence={state.customer_info.tin_number.confidence}
                required
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.customer_info.tin_number.value ?? ''}
              onFocus={() =>
                onHighlightField(state.customer_info.tin_number.bbox, 'Buyer TIN')
              }
              onChange={(e) => updateCustField('tin_number', e.target.value)}
              placeholder="e.g. 0004391542"
              className={`w-full px-3 py-2 rounded-lg border font-mono text-xs focus:outline-none focus:ring-1 ${fieldBorderClass(
                state.customer_info.tin_number.status,
                attentionSet.has('customer_info.tin_number')
              )}`}
            />
          </div>

          {/* Company Name */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Company / Business Name</label>
              <ConfidenceBadge
                status={state.customer_info.company_name.status}
                confidence={state.customer_info.company_name.confidence}
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.customer_info.company_name.value ?? ''}
              onFocus={() =>
                onHighlightField(state.customer_info.company_name.bbox, 'Company Name')
              }
              onChange={(e) => updateCustField('company_name', e.target.value)}
              placeholder="Optional business name"
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-delgone-navy-600"
            />
          </div>

          {/* Phone */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Phone Number</label>
              <ConfidenceBadge
                status={state.customer_info.phone.status}
                confidence={state.customer_info.phone.confidence}
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.customer_info.phone.value ?? ''}
              onFocus={() => onHighlightField(state.customer_info.phone.bbox, 'Phone')}
              onChange={(e) => updateCustField('phone', e.target.value)}
              placeholder="e.g. 0911223344"
              className="w-full px-3 py-2 rounded-lg border border-slate-300 font-mono text-xs focus:outline-none focus:ring-1 focus:ring-delgone-navy-600"
            />
          </div>

          {/* Address */}
          <div className="sm:col-span-2">
            <div className="flex items-center justify-between mb-1">
              <label className="font-semibold text-slate-700">Address</label>
              <ConfidenceBadge
                status={state.customer_info.address.status}
                confidence={state.customer_info.address.confidence}
              />
            </div>
            <input
              type="text"
              disabled={readOnly}
              value={state.customer_info.address.value ?? ''}
              onFocus={() =>
                onHighlightField(state.customer_info.address.bbox, 'Customer Address')
              }
              onChange={(e) => updateCustField('address', e.target.value)}
              placeholder="Sub-city / Woreda / Building"
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs focus:outline-none focus:ring-1 focus:ring-delgone-navy-600"
            />
          </div>
        </div>
      </div>

      {/* Section 3: Extracted Product Lines & Catalog Matching */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex items-center justify-between border-b border-slate-100 pb-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
            3. Extracted Product Lines ({state.items.length})
          </h3>
          {!readOnly && (
            <button
              type="button"
              onClick={addProductLine}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-delgone-navy-50 text-delgone-navy-900 border border-delgone-navy-200 hover:bg-delgone-navy-100 text-xs font-bold"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Line
            </button>
          )}
        </div>

        {/* Pre-VAT Table Pricing Helper Callout */}
        {!readOnly && hasVatExclTableDiscrepancy && (
          <div className="p-3 rounded-lg bg-amber-50 border border-amber-300 text-amber-950 text-xs flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <p className="font-bold text-amber-900">
                VAT-Exclusive Table Unit Prices Detected on Printed Attachment
              </p>
              <p className="text-[11px] text-amber-800 mt-0.5">
                {state.financial_info.vat_pricing_warning ||
                  'This printed document lists pre-VAT line unit prices and adds 15% VAT at the bottom. Delgone ledger entries require VAT-inclusive unit prices so VAT is never added twice.'}
              </p>
            </div>
            <button
              type="button"
              onClick={handleConvertLinesToVatInclusive}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-bold shrink-0 shadow-xs"
            >
              <Calculator className="w-3.5 h-3.5" />
              Convert Line Prices (× 1.15)
            </button>
          </div>
        )}

        {state.items.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500 bg-slate-50 rounded-lg border border-dashed border-slate-300">
            No product lines were automatically detected. Click <strong>Add Line</strong> to enter items manually.
          </div>
        ) : (
          <div className="space-y-3">
            {state.items.map((item, idx) => {
              const q = parseFloat(String(item.quantity.value ?? 0)) || 0;
              const p = parseFloat(String(item.unit_price.value ?? 0)) || 0;
              const d = parseFloat(String(item.discount.value ?? 0)) || 0;
              const calcLineTotal = Math.round((q * p - d) * 100) / 100;
              const statedLine = parseFloat(String(item.line_total.value ?? ''));
              const lineMismatch =
                !isNaN(statedLine) && Math.abs(statedLine - calcLineTotal) > 0.02;

              return (
                <div
                  key={idx}
                  onClick={() =>
                    item.bbox && onHighlightField(item.bbox, `Line #${idx + 1}`)
                  }
                  className={`p-3 rounded-xl border space-y-2.5 text-xs transition-colors ${
                    lineMismatch
                      ? 'border-amber-400 bg-amber-50/30'
                      : 'border-slate-200 bg-slate-50/50'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-bold text-slate-700 bg-white px-2 py-0.5 rounded border border-slate-200">
                        #{idx + 1}
                        {item.item_code ? ` (ID ${item.item_code})` : ''}
                      </span>
                      <ConfidenceBadge
                        status={item.description.status}
                        confidence={item.description.confidence}
                      />
                      {item.matched_product_id && (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[10px] font-bold">
                          <Tag className="w-2.5 h-2.5" />
                          Catalog Linked
                        </span>
                      )}
                    </div>
                    {!readOnly && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          removeProductLine(idx);
                        }}
                        className="text-slate-400 hover:text-rose-600 p-1"
                        title="Remove line"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5">
                    <div className="sm:col-span-5">
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">
                        Product Description *
                      </label>
                      <input
                        type="text"
                        disabled={readOnly}
                        value={item.description.value ?? ''}
                        onFocus={() =>
                          onHighlightField(
                            item.description.bbox || item.bbox,
                            `Line #${idx + 1} Description`
                          )
                        }
                        onChange={(e) => updateItemField(idx, 'description', e.target.value)}
                        placeholder="Item name or description"
                        className={`w-full px-2.5 py-1.5 rounded-lg border text-xs ${fieldBorderClass(
                          item.description.status,
                          attentionSet.has(`items.${idx}.description`)
                        )}`}
                      />
                      {item.original_extracted_description &&
                        item.original_extracted_description !== item.description.value && (
                          <p className="text-[10px] text-slate-500 mt-0.5">
                            Original OCR: <span className="font-mono">{item.original_extracted_description}</span>
                          </p>
                        )}
                    </div>

                    <div className="sm:col-span-2">
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">
                        Unit
                      </label>
                      <input
                        type="text"
                        disabled={readOnly}
                        value={item.unit.value ?? 'pcs'}
                        onChange={(e) => updateItemField(idx, 'unit', e.target.value)}
                        className="w-full px-2 py-1.5 rounded-lg border border-slate-300 bg-white uppercase font-mono text-xs"
                      />
                    </div>

                    <div className="sm:col-span-2">
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">
                        Qty *
                      </label>
                      <input
                        type="number"
                        step="any"
                        disabled={readOnly}
                        value={item.quantity.value ?? ''}
                        onFocus={() =>
                          onHighlightField(
                            item.quantity.bbox || item.bbox,
                            `Line #${idx + 1} Qty`
                          )
                        }
                        onChange={(e) => updateItemField(idx, 'quantity', e.target.value)}
                        className={`w-full px-2 py-1.5 rounded-lg border text-right font-mono text-xs ${fieldBorderClass(
                          item.quantity.status,
                          attentionSet.has(`items.${idx}.quantity`)
                        )}`}
                      />
                    </div>

                    <div className="sm:col-span-3">
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">
                        Unit Price (VAT-Incl.) *
                      </label>
                      <input
                        type="number"
                        step="any"
                        disabled={readOnly}
                        value={item.unit_price.value ?? ''}
                        onFocus={() =>
                          onHighlightField(
                            item.unit_price.bbox || item.bbox,
                            `Line #${idx + 1} Unit Price`
                          )
                        }
                        onChange={(e) => updateItemField(idx, 'unit_price', e.target.value)}
                        className={`w-full px-2 py-1.5 rounded-lg border text-right font-mono text-xs ${fieldBorderClass(
                          item.unit_price.status,
                          attentionSet.has(`items.${idx}.unit_price`)
                        )}`}
                      />
                    </div>
                  </div>

                  {/* Line Total Verification & Catalog Matching Suggestions */}
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {!readOnly &&
                        item.suggested_products.map((sp) => (
                          <button
                            key={sp.product_id}
                            type="button"
                            onClick={() => linkCatalogProduct(idx, sp)}
                            className={`px-2 py-0.5 rounded border text-[10px] font-semibold transition-colors ${
                              item.matched_product_id === sp.product_id
                                ? 'bg-emerald-700 text-white border-emerald-800'
                                : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
                            }`}
                            title={`${sp.match_reason} • Catalog price: ${formatCurrency(sp.default_price)}`}
                          >
                            {item.matched_product_id === sp.product_id ? '✓ ' : 'Match: '}
                            {sp.name} ({Math.round(sp.similarity_score * 100)}%)
                          </button>
                        ))}
                      {!readOnly && (
                        <button
                          type="button"
                          onClick={() =>
                            catalogRowIdx === idx
                              ? setCatalogRowIdx(null)
                              : handleCatalogSearch(idx, '')
                          }
                          className="text-[10px] font-semibold text-delgone-navy-700 hover:underline"
                        >
                          {catalogRowIdx === idx ? 'Close Catalog' : 'Browse Catalog'}
                        </button>
                      )}
                      {!readOnly && item.matched_product_id && (
                        <button
                          type="button"
                          onClick={() => {
                            const next = state.items.map((it, i) =>
                              i === idx ? { ...it, matched_product_id: null } : it
                            );
                            onChange({ ...state, items: next });
                          }}
                          className="text-[10px] text-slate-500 hover:text-rose-600"
                        >
                          (Use Manual Entry)
                        </button>
                      )}
                    </div>

                    <div className="font-mono text-slate-700">
                      {item.line_total.value && (
                        <span className="mr-3 text-slate-500">
                          Stated: <strong>{formatCurrency(item.line_total.value)}</strong>
                        </span>
                      )}
                      <span>
                        Calc Total:{' '}
                        <strong className={lineMismatch ? 'text-amber-700' : 'text-slate-900'}>
                          {formatCurrency(calcLineTotal)}
                        </strong>
                      </span>
                    </div>
                  </div>

                  {catalogRowIdx === idx && !readOnly && (
                    <div className="p-2 rounded-lg bg-white border border-slate-300 space-y-1.5">
                      <input
                        type="text"
                        value={catalogQuery}
                        onChange={(e) => handleCatalogSearch(idx, e.target.value)}
                        placeholder="Filter catalog products..."
                        className="w-full px-2.5 py-1 rounded border border-slate-300 text-xs"
                      />
                      <div className="max-h-32 overflow-y-auto divide-y divide-slate-100">
                        {catalogResults.map((p) => (
                          <button
                            key={p.id}
                            type="button"
                            onClick={() => linkCatalogProduct(idx, p)}
                            className="w-full text-left px-2 py-1 hover:bg-slate-50 flex justify-between text-[11px]"
                          >
                            <span className="font-semibold text-slate-800">{p.name}</span>
                            <span className="font-mono text-slate-600">
                              {formatCurrency(p.default_price)} / {p.unit}
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Section 4: Financial Summary (15% VAT Extraction) & Validation */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-4">
        <div className="flex items-center justify-between border-b border-slate-100 pb-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
            4. VAT-Inclusive Financial Summary & Validation
          </h3>
          <span className="text-[10px] font-bold bg-delgone-navy-50 text-delgone-navy-800 px-2 py-0.5 rounded border border-delgone-navy-200">
            15% VAT Extracted (Never Added Twice)
          </span>
        </div>

        {/* Comparison Grid: Document Stated vs Ledger Calculated */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          {/* Document Stated Column */}
          <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 space-y-2.5">
            <div className="font-bold text-slate-700 text-[11px] uppercase">
              Stated on Scanned Document
            </div>

            <div>
              <div className="flex justify-between mb-0.5">
                <label className="text-slate-600">Stated Subtotal</label>
                <ConfidenceBadge
                  status={state.financial_info.subtotal.status}
                  confidence={state.financial_info.subtotal.confidence}
                />
              </div>
              <input
                type="text"
                disabled={readOnly}
                value={state.financial_info.subtotal.value ?? ''}
                onFocus={() =>
                  onHighlightField(state.financial_info.subtotal.bbox, 'Stated Subtotal')
                }
                onChange={(e) => updateFinField('subtotal', e.target.value)}
                placeholder="Not stated"
                className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white text-right font-mono"
              />
            </div>

            <div>
              <div className="flex justify-between mb-0.5">
                <label className="text-slate-600">Discount (ETB)</label>
                <ConfidenceBadge
                  status={state.financial_info.discount.status}
                  confidence={state.financial_info.discount.confidence}
                />
              </div>
              <input
                type="number"
                step="any"
                min="0"
                disabled={readOnly}
                value={state.financial_info.discount.value ?? ''}
                onFocus={() =>
                  onHighlightField(state.financial_info.discount.bbox, 'Discount')
                }
                onChange={(e) => updateFinField('discount', e.target.value)}
                placeholder="0.00"
                className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white text-right font-mono"
              />
            </div>

            <div>
              <div className="flex justify-between mb-0.5">
                <label className="text-slate-600">Stated VAT Amount</label>
                <ConfidenceBadge
                  status={state.financial_info.vat_amount.status}
                  confidence={state.financial_info.vat_amount.confidence}
                />
              </div>
              <input
                type="text"
                disabled={readOnly}
                value={state.financial_info.vat_amount.value ?? ''}
                onFocus={() =>
                  onHighlightField(state.financial_info.vat_amount.bbox, 'Stated VAT')
                }
                onChange={(e) => updateFinField('vat_amount', e.target.value)}
                placeholder="Not stated"
                className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white text-right font-mono"
              />
            </div>

            <div>
              <div className="flex justify-between mb-0.5">
                <label className="text-slate-600 font-semibold">Stated Grand Total</label>
                <ConfidenceBadge
                  status={state.financial_info.grand_total.status}
                  confidence={state.financial_info.grand_total.confidence}
                />
              </div>
              <input
                type="text"
                disabled={readOnly}
                value={state.financial_info.grand_total.value ?? ''}
                onFocus={() =>
                  onHighlightField(state.financial_info.grand_total.bbox, 'Stated Grand Total')
                }
                onChange={(e) => updateFinField('grand_total', e.target.value)}
                placeholder="Not stated"
                className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white text-right font-mono font-bold"
              />
            </div>
          </div>

          {/* Calculated Ledger Totals Column */}
          <div className="p-3.5 rounded-lg bg-delgone-navy-50/40 border border-delgone-navy-200 flex flex-col justify-between space-y-3">
            <div className="space-y-2">
              <div className="font-bold text-delgone-navy-900 text-[11px] uppercase">
                Calculated Ledger Totals (VAT-Inclusive Model)
              </div>

              <div className="flex justify-between text-slate-600">
                <span>Items Gross (Entered):</span>
                <span className="font-mono font-semibold">
                  {formatCurrency(liveTotals.grossInclusive)}
                </span>
              </div>

              {liveTotals.saleDisc > 0 && (
                <div className="flex justify-between text-rose-600">
                  <span>Less Discount:</span>
                  <span className="font-mono font-semibold">
                    - {formatCurrency(liveTotals.saleDisc)}
                  </span>
                </div>
              )}

              <div className="border border-slate-300 rounded-lg overflow-hidden divide-y divide-slate-200 bg-white mt-2">
                <div className="flex justify-between px-3 py-2 bg-slate-50">
                  <span className="font-semibold text-slate-700">
                    1. Subtotal (excluding VAT):
                  </span>
                  <span className="font-mono font-bold text-slate-900">
                    {formatCurrency(liveTotals.subtotalExclVat)}
                  </span>
                </div>
                <div className="flex justify-between px-3 py-2">
                  <span className="font-semibold text-delgone-navy-900">2. VAT (15%):</span>
                  <span className="font-mono font-bold text-delgone-navy-800">
                    + {formatCurrency(liveTotals.vatAmount)}
                  </span>
                </div>
                <div className="flex justify-between px-3 py-2.5 bg-slate-100 font-bold text-slate-900">
                  <span>3. Grand Total (VAT inclusive):</span>
                  <span className="font-mono font-black text-sm text-delgone-navy-900">
                    {formatCurrency(liveTotals.grandTotal)}
                  </span>
                </div>
              </div>
            </div>

            <div className="text-[11px] text-slate-500">
              Formula: Subtotal = Grand Total ÷ 1.15 • VAT = Grand Total − Subtotal
            </div>
          </div>
        </div>

        {/* Discrepancies List & Mandatory Acknowledgment */}
        {validation && validation.discrepancies.length > 0 && (
          <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-300 text-amber-950 text-xs space-y-2.5">
            <div className="font-bold flex items-center gap-1.5 text-amber-900">
              <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
              <span>Financial Discrepancies Detected ({validation.discrepancies.length})</span>
            </div>
            <ul className="space-y-1.5 text-[11px]">
              {validation.discrepancies.map((d, idx) => (
                <li
                  key={idx}
                  className="p-2 rounded bg-white border border-amber-200 flex flex-col gap-0.5"
                >
                  <span className="font-semibold text-slate-900">{d.message}</span>
                  {(d.stated_value || d.calculated_value) && (
                    <span className="font-mono text-[10px] text-slate-500">
                      Document Stated: {d.stated_value || 'N/A'} | Ledger Calculated:{' '}
                      {d.calculated_value || 'N/A'}
                    </span>
                  )}
                </li>
              ))}
            </ul>

            {!readOnly && (
              <div className="pt-1 space-y-2">
                <label className="flex items-start gap-2 cursor-pointer font-semibold text-amber-950">
                  <input
                    type="checkbox"
                    checked={state.acknowledged_discrepancies}
                    onChange={(e) =>
                      onChange({
                        ...state,
                        acknowledged_discrepancies: e.target.checked,
                      })
                    }
                    className="mt-0.5 rounded border-amber-400 text-amber-700 focus:ring-amber-600"
                  />
                  <span>
                    I have reviewed the discrepancy above and confirm the ledger figures ({formatCurrency(liveTotals.grandTotal)} Grand Total) should be recorded.
                  </span>
                </label>
                {state.acknowledged_discrepancies && (
                  <input
                    type="text"
                    value={state.discrepancy_acknowledgment_note ?? ''}
                    onChange={(e) =>
                      onChange({
                        ...state,
                        discrepancy_acknowledgment_note: e.target.value,
                      })
                    }
                    placeholder="Optional audit note explaining discrepancy resolution..."
                    className="w-full px-3 py-1.5 rounded-lg border border-amber-300 bg-white text-xs"
                  />
                )}
              </div>
            )}
          </div>
        )}

        {/* Explicit Payment Confirmation Section */}
        <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-3 text-xs">
          <label className="flex items-center gap-2 font-bold text-slate-800 cursor-pointer">
            <input
              type="checkbox"
              disabled={readOnly}
              checked={state.record_payment_confirmed}
              onChange={(e) => {
                const checked = e.target.checked;
                onChange({
                  ...state,
                  record_payment_confirmed: checked,
                  payment_method_selected: checked
                    ? state.payment_method_selected === 'credit'
                      ? 'cash'
                      : state.payment_method_selected
                    : 'credit',
                  financial_info: {
                    ...state.financial_info,
                    amount_paid: {
                      ...state.financial_info.amount_paid,
                      value:
                        checked && !state.financial_info.amount_paid.value
                          ? liveTotals.grandTotal.toFixed(2)
                          : state.financial_info.amount_paid.value,
                      status: 'manual',
                    },
                  },
                });
              }}
              className="rounded border-slate-300 text-delgone-navy-800"
            />
            <span>
              Record payment confirmed on this document (leave unchecked for Credit / Unpaid sale)
            </span>
          </label>

          {state.record_payment_confirmed && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
              <div>
                <label className="block font-semibold text-slate-600 mb-1">Payment Method</label>
                <select
                  disabled={readOnly}
                  value={state.payment_method_selected}
                  onChange={(e) =>
                    onChange({
                      ...state,
                      payment_method_selected: e.target.value as any,
                    })
                  }
                  className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white"
                >
                  <option value="cash">Cash</option>
                  <option value="bank_transfer">Bank Transfer</option>
                  <option value="telebirr">Telebirr</option>
                  <option value="cbe_birr">CBE Birr</option>
                </select>
              </div>

              <div>
                <label className="block font-semibold text-slate-600 mb-1">
                  Amount Paid (ETB)
                </label>
                <input
                  type="number"
                  step="any"
                  min="0"
                  disabled={readOnly}
                  value={state.financial_info.amount_paid.value ?? ''}
                  onChange={(e) => updateFinField('amount_paid', e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white font-mono text-right"
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-600 mb-1">
                  Payment Slip / Ref #
                </label>
                <input
                  type="text"
                  disabled={readOnly}
                  value={state.payment_reference ?? ''}
                  onChange={(e) =>
                    onChange({ ...state, payment_reference: e.target.value })
                  }
                  placeholder="Optional bank/slip ref"
                  className="w-full px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white font-mono"
                />
              </div>
            </div>
          )}

          <div className="flex justify-between items-center pt-2 border-t border-slate-200 font-semibold">
            <span className="text-slate-600">Resulting Outstanding Balance:</span>
            <span
              className={`font-mono font-bold ${
                liveTotals.balance > 0 ? 'text-amber-700' : 'text-emerald-700'
              }`}
            >
              {formatCurrency(liveTotals.balance)}
            </span>
          </div>
        </div>

        {/* Notes */}
        <div className="text-xs">
          <label className="block font-semibold text-slate-700 mb-1">
            Transaction Notes (Optional)
          </label>
          <textarea
            rows={2}
            disabled={readOnly}
            value={state.notes ?? ''}
            onChange={(e) => onChange({ ...state, notes: e.target.value })}
            placeholder="Add any counter or document remarks..."
            className="w-full px-3 py-2 rounded-lg border border-slate-300 focus:outline-none focus:ring-1 focus:ring-delgone-navy-600"
          />
        </div>
      </div>

      {/* Action Footer: Re-Validate, Save as Draft, Confirm and Create Sale */}
      {!readOnly && (
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={isSavingDraft || isConfirming}
              onClick={() => onRevalidate(false)}
              className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-xs font-semibold"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isSavingDraft ? 'animate-spin' : ''}`} />
              Check & Validate
            </button>

            <button
              type="button"
              disabled={isSavingDraft || isConfirming}
              onClick={() => onRevalidate(true)}
              className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl border border-delgone-navy-300 bg-delgone-navy-50 hover:bg-delgone-navy-100 text-delgone-navy-900 text-xs font-bold"
            >
              <Save className="w-3.5 h-3.5" />
              {isSavingDraft ? 'Saving Draft...' : 'Save as Draft'}
            </button>
          </div>

          <button
            type="button"
            disabled={isConfirming || isSavingDraft}
            onClick={onConfirmSale}
            className="inline-flex items-center justify-center gap-2 px-6 py-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-bold shadow-md transition-colors disabled:opacity-50"
          >
            {isConfirming ? (
              <RefreshCw className="w-4 h-4 animate-spin" />
            ) : (
              <CheckCircle2 className="w-4 h-4" />
            )}
            {isConfirming ? 'Creating Sale...' : 'Confirm and Create Sale'}
          </button>
        </div>
      )}
    </div>
  );
};
