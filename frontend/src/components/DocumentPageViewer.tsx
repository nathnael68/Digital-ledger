import React, { useEffect, useRef, useState } from 'react';
import {
  RotateCw,
  RotateCcw,
  Crop,
  Trash2,
  Upload,
  ZoomIn,
  ZoomOut,
  ChevronLeft,
  ChevronRight,
  Check,
  X,
  Plus,
  ExternalLink,
  RefreshCw,
} from 'lucide-react';
import { BoundingBox, ScannedDocumentPage } from '../types/documentScan';
import { documentScanService } from '../services/documentScanService';

interface DocumentPageViewerProps {
  documentId: string;
  pages: ScannedDocumentPage[];
  activePageNumber: number;
  onPageChange: (pageNumber: number) => void;
  highlightBox?: { bbox: BoundingBox; label: string } | null;
  editable?: boolean;
  isBusy?: boolean;
  onRotatePage?: (pageId: string, degrees: number) => Promise<void>;
  onCropPage?: (
    pageId: string,
    cropBox: { x: number; y: number; width: number; height: number }
  ) => Promise<void>;
  onReplacePage?: (pageId: string, file: File) => Promise<void>;
  onDeletePage?: (pageId: string) => Promise<void>;
  onAppendPages?: (files: File[]) => Promise<void>;
}

export const DocumentPageViewer: React.FC<DocumentPageViewerProps> = ({
  pages,
  activePageNumber,
  onPageChange,
  highlightBox,
  editable = true,
  isBusy = false,
  onRotatePage,
  onCropPage,
  onReplacePage,
  onDeletePage,
  onAppendPages,
}) => {
  const currentPage =
    pages.find((p) => p.page_number === activePageNumber) || pages[0] || null;

  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [loadingImg, setLoadingImg] = useState(false);
  const [imgError, setImgError] = useState<string | null>(null);
  const [zoom, setZoom] = useState<number>(1);

  // Interactive crop state
  const [isCropping, setIsCropping] = useState(false);
  const [cropRect, setCropRect] = useState<{
    x: number;
    y: number;
    width: number;
    height: number;
  }>({ x: 0.05, y: 0.05, width: 0.9, height: 0.9 });
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);

  const imgContainerRef = useRef<HTMLDivElement | null>(null);
  const replaceInputRef = useRef<HTMLInputElement | null>(null);
  const appendInputRef = useRef<HTMLInputElement | null>(null);

  // Automatically jump to highlighted field's page when employee focuses a field
  useEffect(() => {
    if (
      highlightBox?.bbox?.page_number &&
      highlightBox.bbox.page_number !== activePageNumber &&
      pages.some((p) => p.page_number === highlightBox.bbox.page_number)
    ) {
      onPageChange(highlightBox.bbox.page_number);
    }
  }, [highlightBox, activePageNumber, pages, onPageChange]);

  // Fetch authenticated preview image via blob URL
  useEffect(() => {
    if (!currentPage) {
      setBlobUrl(null);
      return;
    }
    let cancelled = false;
    let createdUrl: string | null = null;
    setLoadingImg(true);
    setImgError(null);

    documentScanService
      .fetchAuthenticatedBlobUrl(currentPage.preview_url)
      .then((url) => {
        if (cancelled) {
          if (typeof URL.revokeObjectURL === 'function') {
            URL.revokeObjectURL(url);
          }
          return;
        }
        createdUrl = url;
        setBlobUrl(url);
      })
      .catch((err: any) => {
        if (!cancelled) {
          setImgError(err?.message || 'Unable to load document preview');
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingImg(false);
      });

    return () => {
      cancelled = true;
      if (createdUrl && typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [currentPage?.id, currentPage?.preview_url]);

  const handleOpenOriginal = async () => {
    if (!currentPage) return;
    try {
      const url = await documentScanService.fetchAuthenticatedBlobUrl(
        currentPage.original_url
      );
      window.open(url, '_blank', 'noopener,noreferrer');
    } catch {
      // ignore
    }
  };

  const getNormalizedPointer = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!imgContainerRef.current) return { x: 0, y: 0 };
    const rect = imgContainerRef.current.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / Math.max(1, rect.height)));
    return { x, y };
  };

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isCropping) return;
    e.preventDefault();
    const pt = getNormalizedPointer(e);
    setDragStart(pt);
    setCropRect({ x: pt.x, y: pt.y, width: 0.05, height: 0.05 });
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isCropping || !dragStart) return;
    const pt = getNormalizedPointer(e);
    const minX = Math.min(dragStart.x, pt.x);
    const minY = Math.min(dragStart.y, pt.y);
    const width = Math.max(0.05, Math.abs(pt.x - dragStart.x));
    const height = Math.max(0.05, Math.abs(pt.y - dragStart.y));
    setCropRect({
      x: minX,
      y: minY,
      width: Math.min(1 - minX, width),
      height: Math.min(1 - minY, height),
    });
  };

  const handleMouseUp = () => {
    if (dragStart) {
      setDragStart(null);
    }
  };

  const applyCrop = async () => {
    if (!currentPage || !onCropPage) return;
    await onCropPage(currentPage.id, cropRect);
    setIsCropping(false);
  };

  if (!currentPage) {
    return (
      <div className="p-8 text-center text-xs text-slate-400 bg-slate-50 rounded-xl border border-slate-200">
        No document pages uploaded.
      </div>
    );
  }

  const showHighlight =
    highlightBox?.bbox && highlightBox.bbox.page_number === currentPage.page_number;

  return (
    <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden flex flex-col">
      {/* Viewer Toolbar */}
      <div className="px-3.5 py-2.5 bg-slate-900 text-white flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={pages.length <= 1 || currentPage.page_number <= 1}
            onClick={() => onPageChange(currentPage.page_number - 1)}
            className="p-1 rounded hover:bg-slate-800 disabled:opacity-30"
            title="Previous page"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <span className="font-mono font-semibold px-1.5">
            Page {currentPage.page_number} of {pages.length}
          </span>
          <button
            type="button"
            disabled={pages.length <= 1 || currentPage.page_number >= pages.length}
            onClick={() => onPageChange(currentPage.page_number + 1)}
            className="p-1 rounded hover:bg-slate-800 disabled:opacity-30"
            title="Next page"
          >
            <ChevronRight className="w-4 h-4" />
          </button>

          <div className="h-4 w-px bg-slate-700 mx-1" />

          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.6, +(z - 0.2).toFixed(2)))}
            className="p-1 rounded hover:bg-slate-800"
            title="Zoom out"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <span className="font-mono text-[11px] text-slate-300 w-10 text-center">
            {Math.round(zoom * 100)}%
          </span>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(2.4, +(z + 0.2).toFixed(2)))}
            className="p-1 rounded hover:bg-slate-800"
            title="Zoom in"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>
        </div>

        {/* Page Edit Actions */}
        <div className="flex flex-wrap items-center gap-1.5">
          {editable && !isCropping && (
            <>
              {onRotatePage && (
                <>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => onRotatePage(currentPage.id, 270)}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] font-medium disabled:opacity-40"
                    title="Rotate 90° counter-clockwise"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    Left
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => onRotatePage(currentPage.id, 90)}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] font-medium disabled:opacity-40"
                    title="Rotate 90° clockwise"
                  >
                    <RotateCw className="w-3.5 h-3.5" />
                    Rotate
                  </button>
                </>
              )}

              {onCropPage && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => {
                    setCropRect({ x: 0.06, y: 0.06, width: 0.88, height: 0.88 });
                    setIsCropping(true);
                  }}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] font-medium disabled:opacity-40"
                  title="Crop document edges"
                >
                  <Crop className="w-3.5 h-3.5" />
                  Crop
                </button>
              )}

              {onReplacePage && (
                <>
                  <input
                    ref={replaceInputRef}
                    type="file"
                    accept="image/jpeg,image/png,application/pdf"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) onReplacePage(currentPage.id, f);
                      e.target.value = '';
                    }}
                  />
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => replaceInputRef.current?.click()}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px] font-medium disabled:opacity-40"
                    title="Replace this page"
                  >
                    <Upload className="w-3.5 h-3.5" />
                    Replace
                  </button>
                </>
              )}

              {onAppendPages && (
                <>
                  <input
                    ref={appendInputRef}
                    type="file"
                    multiple
                    accept="image/jpeg,image/png,application/pdf"
                    className="hidden"
                    onChange={(e) => {
                      const list = e.target.files ? Array.from(e.target.files) : [];
                      if (list.length > 0) onAppendPages(list);
                      e.target.value = '';
                    }}
                  />
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => appendInputRef.current?.click()}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded bg-emerald-700 hover:bg-emerald-600 text-[11px] font-semibold disabled:opacity-40"
                    title="Add another page"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Add Page
                  </button>
                </>
              )}

              {onDeletePage && pages.length > 1 && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => onDeletePage(currentPage.id)}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded bg-rose-900/70 hover:bg-rose-800 text-rose-200 text-[11px] font-medium disabled:opacity-40"
                  title="Remove this page"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              )}
            </>
          )}

          {isCropping && (
            <>
              <span className="text-[11px] text-amber-300 font-medium mr-1">
                Drag across image to select crop area
              </span>
              <button
                type="button"
                disabled={isBusy}
                onClick={applyCrop}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-bold"
              >
                <Check className="w-3.5 h-3.5" />
                Apply Crop
              </button>
              <button
                type="button"
                onClick={() => setIsCropping(false)}
                className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-700 hover:bg-slate-600 text-[11px]"
              >
                <X className="w-3.5 h-3.5" />
                Cancel
              </button>
            </>
          )}

          <button
            type="button"
            onClick={handleOpenOriginal}
            className="p-1 rounded hover:bg-slate-800 text-slate-300"
            title="Open original uploaded file"
          >
            <ExternalLink className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Highlight Indicator Banner */}
      {showHighlight && highlightBox && (
        <div className="px-3.5 py-1.5 bg-emerald-50 border-b border-emerald-200 text-emerald-900 text-[11px] flex items-center justify-between">
          <span>
            Highlighting <strong>{highlightBox.label}</strong> on Page {currentPage.page_number}
          </span>
          <span className="font-mono text-[10px] text-emerald-700">Source Region</span>
        </div>
      )}

      {/* Main Canvas Area */}
      <div className="bg-slate-100 overflow-auto p-3 flex items-start justify-center min-h-[340px] max-h-[72vh]">
        {loadingImg ? (
          <div className="py-24 flex flex-col items-center gap-2 text-slate-500 text-xs">
            <RefreshCw className="w-5 h-5 animate-spin text-delgone-navy-700" />
            <span>Loading secure document preview...</span>
          </div>
        ) : imgError ? (
          <div className="py-16 text-center text-xs text-rose-600 font-medium">{imgError}</div>
        ) : blobUrl ? (
          <div
            ref={imgContainerRef}
            onMouseDown={handleMouseDown}
            onMouseMove={handleMouseMove}
            onMouseUp={handleMouseUp}
            onMouseLeave={handleMouseUp}
            style={{ width: `${Math.round(zoom * 100)}%` }}
            className={`relative inline-block shadow-md border border-slate-300 bg-white select-none ${
              isCropping ? 'cursor-crosshair' : ''
            }`}
          >
            <img
              src={blobUrl}
              alt={currentPage.original_filename}
              draggable={false}
              className="w-full h-auto block"
            />

            {/* Extracted Field Location Highlight Box */}
            {showHighlight && highlightBox && !isCropping && (
              <div
                style={{
                  left: `${Math.max(0, highlightBox.bbox.x * 100 - 0.6)}%`,
                  top: `${Math.max(0, highlightBox.bbox.y * 100 - 0.6)}%`,
                  width: `${Math.min(100, highlightBox.bbox.width * 100 + 1.2)}%`,
                  height: `${Math.min(100, highlightBox.bbox.height * 100 + 1.2)}%`,
                }}
                className="pointer-events-none absolute border-2 border-emerald-500 bg-emerald-400/25 rounded-xs shadow-[0_0_0_3px_rgba(16,185,129,0.25)] transition-all duration-150"
              >
                <span className="absolute -top-5 left-0 bg-emerald-700 text-white text-[9px] font-bold px-1.5 py-0.5 rounded whitespace-nowrap shadow">
                  {highlightBox.label}
                </span>
              </div>
            )}

            {/* Crop Overlay Rectangle */}
            {isCropping && (
              <div
                style={{
                  left: `${cropRect.x * 100}%`,
                  top: `${cropRect.y * 100}%`,
                  width: `${cropRect.width * 100}%`,
                  height: `${cropRect.height * 100}%`,
                }}
                className="pointer-events-none absolute border-2 border-amber-400 bg-amber-300/20 shadow-[0_0_0_9999px_rgba(15,23,42,0.45)]"
              />
            )}
          </div>
        ) : null}
      </div>

      {/* Multi-page Strip */}
      {pages.length > 1 && (
        <div className="px-3 py-2 bg-slate-50 border-t border-slate-200 flex items-center gap-2 overflow-x-auto text-xs">
          {pages.map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => onPageChange(p.page_number)}
              className={`px-2.5 py-1 rounded-md font-semibold whitespace-nowrap border transition-colors ${
                p.page_number === currentPage.page_number
                  ? 'bg-delgone-navy-800 text-white border-delgone-navy-900'
                  : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
              }`}
            >
              Page {p.page_number}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
