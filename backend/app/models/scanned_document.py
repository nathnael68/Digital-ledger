import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, List, Optional
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    LargeBinary,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.db.base import Base


class ScannedDocument(Base):
    """
    Represents a scanned or uploaded sales document (single/multi-page images or PDF),
    tracking its OCR processing state, extracted fields, employee review state,
    financial validation results, and linkage to a confirmed Sale record.
    """

    __tablename__ = "scanned_documents"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Processing states:
    # 'uploaded', 'processing', 'extraction_completed', 'review_required',
    # 'ready_for_confirmation', 'saved', 'failed'
    status: Mapped[str] = mapped_column(
        String(40), default="uploaded", nullable=False, index=True
    )
    is_draft: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    ocr_provider: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    document_type_detected: Mapped[Optional[str]] = mapped_column(
        String(80), nullable=True
    )
    page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Machine OCR & structured extraction payloads (never written to application logs)
    raw_ocr_payload: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    extracted_data: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    reviewed_data: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    validation_summary: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Finalized Sale link (RESTRICT prevents deleting a sale or orphaning financial records)
    sale_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sales.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
        index=True,
    )
    confirm_idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, unique=True, index=True
    )

    # Actor & lifecycle timestamps
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    processed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    confirmed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    processed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Relationships
    pages: Mapped[List["ScannedDocumentPage"]] = relationship(
        "ScannedDocumentPage",
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="ScannedDocumentPage.page_number",
    )
    sale: Mapped[Optional["Sale"]] = relationship(
        "Sale", back_populates="scanned_documents"
    )
    uploader: Mapped["User"] = relationship("User", foreign_keys=[uploaded_by])
    processor: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[processed_by]
    )
    confirmer: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[confirmed_by]
    )


class ScannedDocumentPage(Base):
    """
    Individual page belonging to a ScannedDocument.
    Stores secure internal storage keys (never public filesystem paths),
    validated MIME type, SHA-256 content hash, and image dimensions/rotation.
    """

    __tablename__ = "scanned_document_pages"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("scanned_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(50), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    preview_storage_key: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True
    )
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    width_px: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    height_px: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rotation_degrees: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    original_bytes: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    preview_bytes: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    document: Mapped["ScannedDocument"] = relationship(
        "ScannedDocument", back_populates="pages"
    )


class DocumentScanSetting(Base):
    """
    Administrator-configurable settings for document scanning limits,
    confidence thresholds, and unfinalized upload retention policies.
    """

    __tablename__ = "document_scan_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    max_file_size_mb: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    max_pages_per_document: Mapped[int] = mapped_column(
        Integer, default=10, nullable=False
    )
    high_confidence_threshold: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), default=Decimal("0.85"), nullable=False
    )
    low_confidence_threshold: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), default=Decimal("0.60"), nullable=False
    )
    unfinalized_retention_days: Mapped[int] = mapped_column(
        Integer, default=30, nullable=False
    )
    active_ocr_provider: Mapped[str] = mapped_column(
        String(50), default="rapidocr", nullable=False
    )
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
