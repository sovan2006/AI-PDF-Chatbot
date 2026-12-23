"""Create document chunks table.

Revision ID: a2f31c4d9e80
Revises: 36d201eb68a4
"""

import sqlalchemy as sa
from alembic import op

revision = "a2f31c4d9e80"
down_revision = "36d201eb68a4"
branch_labels = None
depends_on = None

SCHEMA = "documind"
TABLE = "document_chunks"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column(
            "document_id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "chunk_index",
            sa.Integer(),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "page_number",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "page_chunk_index",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "start_char",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "end_char",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "text",
            sa.Text(),
            nullable=False,
        ),
        sa.Column(
            "sha256",
            sa.String(length=64),
            nullable=False,
        ),
        sa.Column(
            "text_source",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column(
            "normalization_status",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column(
            "chunking_version",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "document_id",
            "chunk_index",
            name=op.f("pk_document_chunks"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "page_number"],
            [
                "documind.document_pages.document_id",
                "documind.document_pages.page_number",
            ],
            name="fk_document_chunks_page_document_pages",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "document_id",
            "page_number",
            "page_chunk_index",
            name="uq_document_chunks_page_chunk_index",
        ),
        sa.CheckConstraint(
            "chunk_index BETWEEN 1 AND 20000",
            name=op.f("ck_document_chunks_valid_chunk_index"),
        ),
        sa.CheckConstraint(
            "page_number BETWEEN 1 AND 500",
            name=op.f("ck_document_chunks_valid_page_number"),
        ),
        sa.CheckConstraint(
            "page_chunk_index BETWEEN 1 AND 20000",
            name=op.f("ck_document_chunks_valid_page_chunk_index"),
        ),
        sa.CheckConstraint(
            "start_char >= 0 AND end_char > start_char AND end_char <= 200000",
            name=op.f("ck_document_chunks_valid_offsets"),
        ),
        sa.CheckConstraint(
            "char_length(text) BETWEEN 1 AND 4000 AND "
            "char_length(text) = end_char - start_char",
            name=op.f("ck_document_chunks_valid_text_length"),
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_document_chunks_valid_sha256"),
        ),
        sa.CheckConstraint(
            "text_source IN ('native', 'ocr')",
            name=op.f("ck_document_chunks_valid_text_source"),
        ),
        sa.CheckConstraint(
            "normalization_status IN ('usable', 'review')",
            name=op.f("ck_document_chunks_valid_normalization_status"),
        ),
        sa.CheckConstraint(
            "chunking_version >= 1",
            name=op.f("ck_document_chunks_valid_chunking_version"),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table(
        TABLE,
        schema=SCHEMA,
    )
