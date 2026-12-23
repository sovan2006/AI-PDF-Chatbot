"""Add page normalization metadata.

Revision ID: 7fa564e980c1
Revises: 51914ba39096
"""

import sqlalchemy as sa
from alembic import op

revision = "7fa564e980c1"
down_revision = "51914ba39096"
branch_labels = None
depends_on = None

SCHEMA = "documind"
TABLE = "document_pages"

CHECKS = (
    (
        "ck_document_pages_valid_normalized_text_length",
        "normalized_text IS NULL OR char_length(normalized_text) <= 200000",
    ),
    (
        "ck_document_pages_valid_normalization_status",
        "normalization_status IS NULL OR "
        "normalization_status IN ('empty', 'review', 'usable')",
    ),
    (
        "ck_document_pages_valid_normalization_version",
        "normalization_version IS NULL OR normalization_version >= 1",
    ),
    (
        "ck_document_pages_valid_normalization_state",
        "num_nonnulls(normalized_text, normalization_status, "
        "normalization_version, normalized_at) IN (0, 4)",
    ),
    (
        "ck_document_pages_valid_normalization_ocr",
        "normalization_status IS NULL OR needs_ocr = (normalization_status = 'empty')",
    ),
)


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column("normalized_text", sa.Text(), nullable=True),
        schema=SCHEMA,
    )

    op.add_column(
        TABLE,
        sa.Column(
            "normalization_status",
            sa.String(length=16),
            nullable=True,
        ),
        schema=SCHEMA,
    )

    op.add_column(
        TABLE,
        sa.Column(
            "normalization_version",
            sa.Integer(),
            nullable=True,
        ),
        schema=SCHEMA,
    )

    op.add_column(
        TABLE,
        sa.Column(
            "normalized_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        schema=SCHEMA,
    )

    for name, condition in CHECKS:
        op.create_check_constraint(
            op.f(name),
            TABLE,
            condition,
            schema=SCHEMA,
        )


def downgrade() -> None:
    for name, _ in reversed(CHECKS):
        op.drop_constraint(
            op.f(name),
            TABLE,
            type_="check",
            schema=SCHEMA,
        )

    for column in (
        "normalized_at",
        "normalization_version",
        "normalization_status",
        "normalized_text",
    ):
        op.drop_column(TABLE, column, schema=SCHEMA)
