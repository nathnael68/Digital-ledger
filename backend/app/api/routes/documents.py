import os
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_active_admin, get_current_user
from backend.app.db.session import get_db
from backend.app.models.user import User
from backend.app.schemas.document_scan import (
    DocumentConfirmInput,
    DocumentReviewUpdateInput,
    DocumentScanSettingsResponse,
    DocumentScanSettingsUpdate,
    PageTransformInput,
    ScannedDocumentDetailResponse,
    ScannedDocumentListResponse,
)
from backend.app.schemas.sale import SaleDetailResponse
from backend.app.services.document_scan_service import (
    _check_document_access,
    _load_document_or_404,
    build_document_detail_response,
    confirm_document_and_create_sale,
    delete_unfinalized_document,
    get_authorized_page_file,
    get_scan_settings_response,
    list_scanned_documents,
    process_scanned_document_ocr,
    purge_expired_unfinalized_documents,
    remove_document_page,
    replace_document_page,
    transform_document_page,
    update_document_review,
    update_scan_settings,
    upload_scanned_document,
)

router = APIRouter(prefix="/documents", tags=["Document Scanning & OCR"])


@router.get("/settings", response_model=DocumentScanSettingsResponse)
def read_document_scan_settings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentScanSettingsResponse:
    """Returns active upload size/page limits and confidence thresholds."""
    return get_scan_settings_response(db)


@router.put("/settings", response_model=DocumentScanSettingsResponse)
def modify_document_scan_settings(
    settings_in: DocumentScanSettingsUpdate,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_active_admin),
) -> DocumentScanSettingsResponse:
    """Administrator-only: update document scanning limits, OCR provider, and retention policy."""
    return update_scan_settings(db=db, update_in=settings_in, admin_user=current_admin)


@router.post("/purge-expired")
def run_unfinalized_retention_cleanup(
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_active_admin),
) -> dict:
    """Administrator-only: purges expired unfinalized/failed document uploads while preserving finalized sales."""
    return purge_expired_unfinalized_documents(db=db, admin_user=current_admin)


@router.post("/upload", response_model=ScannedDocumentDetailResponse, status_code=status.HTTP_201_CREATED)
async def upload_document_files(
    files: List[UploadFile] = File(..., description="One or more JPG, PNG, or PDF files"),
    document_id: Optional[uuid.UUID] = Query(
        None, description="Optional existing unfinalized document ID to append pages to"
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentDetailResponse:
    """
    Uploads single or multi-page document images/PDFs into private authenticated storage.
    Validates binary magic bytes, file sizes, and page count limits.
    """
    return await upload_scanned_document(
        db=db,
        files=files,
        current_user=current_user,
        existing_document_id=document_id,
    )


@router.get("", response_model=ScannedDocumentListResponse)
def get_scanned_documents_list(
    status_filter: Optional[str] = Query(None, alias="status"),
    drafts_only: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentListResponse:
    """
    Lists scanned documents and drafts.
    Sales employees see only their own documents; administrators can inspect all documents.
    """
    return list_scanned_documents(
        db=db,
        current_user=current_user,
        status_filter=status_filter,
        drafts_only=drafts_only,
        page=page,
        page_size=page_size,
    )


@router.get("/{document_id}", response_model=ScannedDocumentDetailResponse)
def get_scanned_document_detail(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentDetailResponse:
    """Retrieves full extraction, review, validation, and page metadata for a scanned document."""
    doc = _load_document_or_404(db, document_id)
    _check_document_access(doc, current_user, write_access=False)
    return build_document_detail_response(doc)


@router.get("/{document_id}/pages/{page_id}/preview")
def stream_document_page_preview(
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """Streams the authenticated PNG preview image of a document page."""
    path, mime, fname = get_authorized_page_file(
        db=db,
        document_id=document_id,
        page_id=page_id,
        current_user=current_user,
        preview=True,
    )
    if not os.path.exists(path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Preview file not found on storage",
        )
    return FileResponse(
        path=path,
        media_type=mime,
        filename=fname,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/{document_id}/pages/{page_id}/original")
def stream_document_page_original(
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """Streams the authenticated original uploaded file (JPG/PNG/PDF) for a page."""
    path, mime, fname = get_authorized_page_file(
        db=db,
        document_id=document_id,
        page_id=page_id,
        current_user=current_user,
        preview=False,
    )
    if not os.path.exists(path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Original document file not found on storage",
        )
    return FileResponse(
        path=path,
        media_type=mime,
        filename=fname,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    "/{document_id}/pages/{page_id}/transform",
    response_model=ScannedDocumentDetailResponse,
)
def rotate_or_crop_page(
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    transform_in: PageTransformInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentDetailResponse:
    """Rotates (90/180/270) or crops an uploaded document page prior to confirmation."""
    return transform_document_page(
        db=db,
        document_id=document_id,
        page_id=page_id,
        transform_in=transform_in,
        current_user=current_user,
    )


@router.put(
    "/{document_id}/pages/{page_id}/replace",
    response_model=ScannedDocumentDetailResponse,
)
async def replace_page_upload(
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentDetailResponse:
    """Replaces an uploaded page image or single-page PDF before processing/confirmation."""
    return await replace_document_page(
        db=db,
        document_id=document_id,
        page_id=page_id,
        file=file,
        current_user=current_user,
    )


@router.delete(
    "/{document_id}/pages/{page_id}",
    response_model=ScannedDocumentDetailResponse,
)
def delete_single_page(
    document_id: uuid.UUID,
    page_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentDetailResponse:
    """Removes a page from a multi-page scanned document."""
    return remove_document_page(
        db=db,
        document_id=document_id,
        page_id=page_id,
        current_user=current_user,
    )


@router.post("/{document_id}/process", response_model=ScannedDocumentDetailResponse)
def process_document_ocr_endpoint(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentDetailResponse:
    """Runs or retries OCR extraction, catalog matching, and financial validation on the document."""
    return process_scanned_document_ocr(
        db=db,
        document_id=document_id,
        current_user=current_user,
    )


@router.put("/{document_id}/review", response_model=ScannedDocumentDetailResponse)
def save_review_or_draft(
    document_id: uuid.UUID,
    review_in: DocumentReviewUpdateInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScannedDocumentDetailResponse:
    """
    Updates reviewed fields, re-validates VAT-inclusive totals and duplicates,
    and optionally saves the document review as a draft (`save_as_draft: true`).
    """
    return update_document_review(
        db=db,
        document_id=document_id,
        review_in=review_in,
        current_user=current_user,
    )


@router.post(
    "/{document_id}/confirm",
    response_model=SaleDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def confirm_and_create_sale_from_document(
    document_id: uuid.UUID,
    confirm_in: DocumentConfirmInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SaleDetailResponse:
    """
    Confirms the employee-reviewed extracted data, creates a finalized Sale record
    using existing sales business logic, and attaches the original scanned document.
    """
    return confirm_document_and_create_sale(
        db=db,
        document_id=document_id,
        confirm_in=confirm_in,
        current_user=current_user,
    )


@router.delete("/{document_id}")
def delete_scanned_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Removes an unfinalized uploaded/draft/failed document.
    Deletion of documents attached to finalized sales is strictly blocked.
    """
    return delete_unfinalized_document(
        db=db,
        document_id=document_id,
        current_user=current_user,
    )
