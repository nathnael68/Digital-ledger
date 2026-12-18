"""add persistent binary storage columns to scanned_document_pages

Revision ID: 9c4e52f03b21
Revises: 8b3d41e92a10
Create Date: 2026-12-18 16:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9c4e52f03b21"
down_revision: Union[str, None] = "8b3d41e92a10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "scanned_document_pages",
        sa.Column("original_bytes", sa.LargeBinary(), nullable=True),
    )
    op.add_column(
        "scanned_document_pages",
        sa.Column("preview_bytes", sa.LargeBinary(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("scanned_document_pages", "preview_bytes")
    op.drop_column("scanned_document_pages", "original_bytes")
