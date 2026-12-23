from datetime import datetime
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class EmbeddingProfile(Base):
    __tablename__ = "embedding_profiles"

    __table_args__ = (
        UniqueConstraint(
            "model_id",
            "model_revision",
            "pipeline_version",
            name="uq_embedding_profiles_model_version",
        ),
        CheckConstraint(
            "profile_id ~ '^[0-9a-f]{64}$'",
            name="valid_profile_id",
        ),
        CheckConstraint(
            "char_length(trim(model_id)) > 0",
            name="valid_model_id",
        ),
        CheckConstraint(
            "model_revision ~ '^[0-9a-f]{40}$'",
            name="valid_model_revision",
        ),
        CheckConstraint(
            "pipeline_version >= 1",
            name="valid_pipeline_version",
        ),
        CheckConstraint(
            "dimensions = 384",
            name="valid_dimensions",
        ),
        CheckConstraint(
            "max_tokens = 512",
            name="valid_max_tokens",
        ),
    )

    profile_id: Mapped[str] = mapped_column(String(64), primary_key=True)

    model_id: Mapped[str] = mapped_column(String(160), nullable=False)

    model_revision: Mapped[str] = mapped_column(String(40), nullable=False)

    pipeline_version: Mapped[int] = mapped_column(Integer, nullable=False)

    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)

    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class DocumentChunkEmbedding(Base):
    __tablename__ = "document_chunk_embeddings"

    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "chunk_index", "chunk_sha256"],
            [
                "documind.document_chunks.document_id",
                "documind.document_chunks.chunk_index",
                "documind.document_chunks.sha256",
            ],
            name="fk_chunk_embeddings_source_chunk",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["profile_id"],
            ["documind.embedding_profiles.profile_id"],
            name="fk_chunk_embeddings_profile",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "chunk_index BETWEEN 1 AND 20000",
            name="valid_chunk_index",
        ),
        CheckConstraint(
            "segment_index BETWEEN 1 AND 4000",
            name="valid_segment_index",
        ),
        CheckConstraint(
            "start_char >= 0 AND end_char > start_char AND end_char <= 4000",
            name="valid_segment_offsets",
        ),
        CheckConstraint(
            "chunk_sha256 ~ '^[0-9a-f]{64}$'",
            name="valid_chunk_sha256",
        ),
        CheckConstraint(
            "segment_sha256 ~ '^[0-9a-f]{64}$'",
            name="valid_segment_sha256",
        ),
        CheckConstraint(
            "token_count BETWEEN 1 AND 512",
            name="valid_token_count",
        ),
        CheckConstraint(
            "public.vector_norm(embedding) BETWEEN 0.999 AND 1.001",
            name="valid_embedding_norm",
        ),
        Index(
            "ix_chunk_embeddings_profile_document",
            "profile_id",
            "document_id",
        ),
    )

    document_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)

    chunk_index: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=False,
    )

    profile_id: Mapped[str] = mapped_column(String(64), primary_key=True)

    segment_index: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=False,
    )

    chunk_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    segment_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    start_char: Mapped[int] = mapped_column(Integer, nullable=False)

    end_char: Mapped[int] = mapped_column(Integer, nullable=False)

    token_count: Mapped[int] = mapped_column(Integer, nullable=False)

    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
