"""add scanned documents and settings

Revision ID: 8b3d41e92a10
Revises: 76f36676209e
Create Date: 2026-12-08 11:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "8b3d41e92a10"
down_revision: Union[str, None] = "76f36676209e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scanned_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="uploaded"),
        sa.Column("is_draft", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("ocr_provider", sa.String(length=50), nullable=True),
        sa.Column("document_type_detected", sa.String(length=80), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("raw_ocr_payload", sa.JSON(), nullable=True),
        sa.Column("extracted_data", sa.JSON(), nullable=True),
        sa.Column("reviewed_data", sa.JSON(), nullable=True),
        sa.Column("validation_summary", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("sale_id", sa.Uuid(), nullable=True),
        sa.Column("confirm_idempotency_key", sa.String(length=100), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=False),
        sa.Column("processed_by", sa.Uuid(), nullable=True),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["sale_id"], ["sales.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["processed_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["confirmed_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["deleted_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sale_id"),
        sa.UniqueConstraint("confirm_idempotency_key"),
    )
    op.create_index("ix_scanned_documents_status", "scanned_documents", ["status"])
    op.create_index("ix_scanned_documents_is_draft", "scanned_documents", ["is_draft"])
    op.create_index("ix_scanned_documents_sale_id", "scanned_documents", ["sale_id"])
    op.create_index("ix_scanned_documents_uploaded_by", "scanned_documents", ["uploaded_by"])
    op.create_index("ix_scanned_documents_is_deleted", "scanned_documents", ["is_deleted"])
    op.create_index("ix_scanned_documents_created_at", "scanned_documents", ["created_at"])

    op.create_table(
        "scanned_document_pages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=50), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("preview_storage_key", sa.String(length=255), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("width_px", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("height_px", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rotation_degrees", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sha256_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["document_id"], ["scanned_documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key"),
        sa.UniqueConstraint("preview_storage_key"),
    )
    op.create_index("ix_scanned_document_pages_document_id", "scanned_document_pages", ["document_id"])
    op.create_index("ix_scanned_document_pages_sha256_hash", "scanned_document_pages", ["sha256_hash"])

    op.create_table(
        "document_scan_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("max_file_size_mb", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("max_pages_per_document", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("high_confidence_threshold", sa.Numeric(precision=4, scale=2), nullable=False, server_default="0.85"),
        sa.Column("low_confidence_threshold", sa.Numeric(precision=4, scale=2), nullable=False, server_default="0.60"),
        sa.Column("unfinalized_retention_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("active_ocr_provider", sa.String(length=50), nullable=False, server_default="rapidocr"),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("document_scan_settings")
    op.drop_index("ix_scanned_document_pages_sha256_hash", table_name="scanned_document_pages")
    op.drop_index("ix_scanned_document_pages_document_id", table_name="scanned_document_pages")
    op.drop_table("scanned_document_pages")
    op.drop_index("ix_scanned_documents_created_at", table_name="scanned_documents")
    op.drop_index("ix_scanned_documents_is_deleted", table_name="scanned_documents")
    op.drop_index("ix_scanned_documents_uploaded_by", table_name="scanned_documents")
    op.drop_index("ix_scanned_documents_sale_id", table_name="scanned_documents")
    op.drop_index("ix_scanned_documents_is_draft", table_name="scanned_documents")
    op.drop_index("ix_scanned_documents_status", table_name="scanned_documents")
    op.drop_table("scanned_documents")
