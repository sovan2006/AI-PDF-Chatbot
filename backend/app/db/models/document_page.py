from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DocumentPage(Base):
    __tablename__ = "document_pages"

    __table_args__ = (
        CheckConstraint(
            "page_number BETWEEN 1 AND 500",
            name="valid_page_number",
        ),
        CheckConstraint(
            "char_length(raw_text) <= 200000",
            name="valid_text_length",
        ),
        CheckConstraint(
            "normalized_text IS NULL OR char_length(normalized_text) <= 200000",
            name="valid_normalized_text_length",
        ),
        CheckConstraint(
            "normalization_status IS NULL OR "
            "normalization_status IN ('empty', 'review', 'usable')",
            name="valid_normalization_status",
        ),
        CheckConstraint(
            "normalization_version IS NULL OR normalization_version >= 1",
            name="valid_normalization_version",
        ),
        CheckConstraint(
            "num_nonnulls(normalized_text, normalization_status, "
            "normalization_version, normalized_at) IN (0, 4)",
            name="valid_normalization_state",
        ),
        CheckConstraint(
            "normalization_status IS NULL OR "
            "needs_ocr = (normalization_status = 'empty')",
            name="valid_normalization_ocr",
        ),
        CheckConstraint(
            "ocr_text IS NULL OR char_length(ocr_text) <= 200000 ",
            name="valid_ocr_text_length",
        ),
        CheckConstraint(
            "         num_nonnulls(             ocr_status, text_source, "
            "ocr_text,             ocr_error, ocr_languages, "
            "ocr_processed_at         ) = 0         OR ( "
            "ocr_processed_at IS NOT NULL             AND "
            "normalization_status IS NOT NULL             AND text_source "
            "IS NOT NULL             AND CASE                 WHEN "
            "ocr_status = 'not_required' THEN "
            "text_source = 'native'                     AND "
            "normalization_status IN ('review', 'usable') "
            "AND ocr_text IS NULL                     AND ocr_error IS "
            "NULL                 WHEN ocr_status = 'recognized' THEN "
            "text_source = 'ocr'                     AND "
            "normalization_status IN ('review', 'usable') "
            "AND ocr_text IS NOT NULL                     AND ocr_error "
            "IS NULL                 WHEN ocr_status = 'empty' THEN "
            "text_source = 'native'                     AND "
            "normalization_status = 'empty'                     AND "
            "ocr_text IS NOT NULL                     AND ocr_error IS "
            "NULL                 WHEN ocr_status = 'failed' THEN "
            "text_source = 'native'                     AND "
            "normalization_status = 'empty'                     AND "
            "ocr_text IS NULL                     AND ocr_error IS NOT "
            "NULL                     AND ocr_error ~ "
            "'^OCR_[A-Z0-9_]{1,60}$'                 WHEN ocr_status = "
            "'skipped_budget' THEN                     text_source = "
            "'native'                     AND normalization_status = "
            "'empty'                     AND ocr_text IS NULL "
            "AND ocr_error IS NULL                 ELSE FALSE "
            "END             AND CASE                 WHEN ocr_status IN "
            "(                     'recognized', 'empty', 'failed' "
            ") THEN                     ocr_languages IN ( "
            "'eng', 'ben', 'hin',                         'eng+ben', "
            "'eng+hin',                         'ben+eng', 'ben+hin', "
            "'hin+eng', 'hin+ben',                         'eng+ben+hin', "
            "'eng+hin+ben',                         'ben+eng+hin', "
            "'ben+hin+eng',                         'hin+eng+ben', "
            "'hin+ben+eng'                     )                 ELSE "
            "ocr_languages IS NULL             END         ) IS TRUE ",
            name="valid_ocr_metadata",
        ),
    )

    document_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "documind.documents.id",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )

    page_number: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=False,
    )

    raw_text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    needs_ocr: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    normalized_text: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    normalization_status: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
    )

    normalization_version: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    normalized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    ocr_text: Mapped[str | None] = mapped_column(
        sa.Text(),
        nullable=True,
    )

    ocr_status: Mapped[str | None] = mapped_column(
        sa.String(20),
        nullable=True,
    )

    text_source: Mapped[str | None] = mapped_column(
        sa.String(16),
        nullable=True,
    )

    ocr_error: Mapped[str | None] = mapped_column(
        sa.String(64),
        nullable=True,
    )

    ocr_languages: Mapped[str | None] = mapped_column(
        sa.String(11),
        nullable=True,
    )

    ocr_processed_at: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
