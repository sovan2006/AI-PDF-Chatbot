"""Add document page OCR metadata.

Revision ID: 36d201eb68a4
Revises: 7fa564e980c1
"""

import sqlalchemy as sa
from alembic import op

revision = "36d201eb68a4"
down_revision = "7fa564e980c1"
branch_labels = None
depends_on = None

SCHEMA = "documind"
TABLE = "document_pages"

CHECKS = (
    (
        "valid_ocr_text_length",
        "ocr_text IS NULL OR char_length(ocr_text) <= 200000",
    ),
    (
        "valid_ocr_metadata",
        """
        num_nonnulls(
            ocr_status, text_source, ocr_text,
            ocr_error, ocr_languages, ocr_processed_at
        ) = 0
        OR (
            ocr_processed_at IS NOT NULL
            AND normalization_status IS NOT NULL
            AND text_source IS NOT NULL
            AND CASE
                WHEN ocr_status = 'not_required' THEN
                    text_source = 'native'
                    AND normalization_status IN ('review', 'usable')
                    AND ocr_text IS NULL
                    AND ocr_error IS NULL
                WHEN ocr_status = 'recognized' THEN
                    text_source = 'ocr'
                    AND normalization_status IN ('review', 'usable')
                    AND ocr_text IS NOT NULL
                    AND ocr_error IS NULL
                WHEN ocr_status = 'empty' THEN
                    text_source = 'native'
                    AND normalization_status = 'empty'
                    AND ocr_text IS NOT NULL
                    AND ocr_error IS NULL
                WHEN ocr_status = 'failed' THEN
                    text_source = 'native'
                    AND normalization_status = 'empty'
                    AND ocr_text IS NULL
                    AND ocr_error IS NOT NULL
                    AND ocr_error ~ '^OCR_[A-Z0-9_]{1,60}$'
                WHEN ocr_status = 'skipped_budget' THEN
                    text_source = 'native'
                    AND normalization_status = 'empty'
                    AND ocr_text IS NULL
                    AND ocr_error IS NULL
                ELSE FALSE
            END
            AND CASE
                WHEN ocr_status IN (
                    'recognized', 'empty', 'failed'
                ) THEN
                    ocr_languages IN (
                        'eng', 'ben', 'hin',
                        'eng+ben', 'eng+hin',
                        'ben+eng', 'ben+hin',
                        'hin+eng', 'hin+ben',
                        'eng+ben+hin', 'eng+hin+ben',
                        'ben+eng+hin', 'ben+hin+eng',
                        'hin+eng+ben', 'hin+ben+eng'
                    )
                ELSE ocr_languages IS NULL
            END
        ) IS TRUE
        """,
    ),
)


def upgrade() -> None:
    columns = (
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("ocr_status", sa.String(20), nullable=True),
        sa.Column("text_source", sa.String(16), nullable=True),
        sa.Column("ocr_error", sa.String(64), nullable=True),
        sa.Column("ocr_languages", sa.String(11), nullable=True),
        sa.Column(
            "ocr_processed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    for column in columns:
        op.add_column(TABLE, column, schema=SCHEMA)

    for name, condition in CHECKS:
        op.create_check_constraint(
            op.f(f"ck_document_pages_{name}"),
            TABLE,
            condition,
            schema=SCHEMA,
        )


def downgrade() -> None:
    for name, _ in reversed(CHECKS):
        op.drop_constraint(
            op.f(f"ck_document_pages_{name}"),
            TABLE,
            type_="check",
            schema=SCHEMA,
        )

    for column in (
        "ocr_processed_at",
        "ocr_languages",
        "ocr_error",
        "text_source",
        "ocr_status",
        "ocr_text",
    ):
        op.drop_column(TABLE, column, schema=SCHEMA)
