from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    __table_args__ = (
        Index(
            "ix_document_chunks_fts",
            sql_text("to_tsvector('simple'::regconfig, text)"),
            postgresql_using="gin",
        ),
        UniqueConstraint(
            "document_id",
            "chunk_index",
            "sha256",
            name="uq_document_chunks_embedding_source",
        ),
        ForeignKeyConstraint(
            ["document_id", "page_number"],
            [
                "documind.document_pages.document_id",
                "documind.document_pages.page_number",
            ],
            name="fk_document_chunks_page_document_pages",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "document_id",
            "page_number",
            "page_chunk_index",
            name="uq_document_chunks_page_chunk_index",
        ),
        CheckConstraint(
            "chunk_index BETWEEN 1 AND 20000",
            name="valid_chunk_index",
        ),
        CheckConstraint(
            "page_number BETWEEN 1 AND 500",
            name="valid_page_number",
        ),
        CheckConstraint(
            "page_chunk_index BETWEEN 1 AND 20000",
            name="valid_page_chunk_index",
        ),
        CheckConstraint(
            "start_char >= 0 AND end_char > start_char AND end_char <= 200000",
            name="valid_offsets",
        ),
        CheckConstraint(
            "char_length(text) BETWEEN 1 AND 4000 AND "
            "char_length(text) = end_char - start_char",
            name="valid_text_length",
        ),
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name="valid_sha256",
        ),
        CheckConstraint(
            "text_source IN ('native', 'ocr')",
            name="valid_text_source",
        ),
        CheckConstraint(
            "normalization_status IN ('usable', 'review')",
            name="valid_normalization_status",
        ),
        CheckConstraint(
            "chunking_version >= 1",
            name="valid_chunking_version",
        ),
    )

    document_id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
    )

    chunk_index: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=False,
    )

    page_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    page_chunk_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    start_char: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    end_char: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    text_source: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )

    normalization_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )

    chunking_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
