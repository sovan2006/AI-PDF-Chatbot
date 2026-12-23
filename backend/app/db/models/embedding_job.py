from datetime import datetime
from uuid import UUID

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
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class EmbeddingJob(Base):
    __tablename__ = "embedding_jobs"

    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "chunk_index",
            "profile_id",
            name="uq_embedding_jobs_chunk_profile",
        ),
        ForeignKeyConstraint(
            ["document_id", "chunk_index", "chunk_sha256"],
            [
                "documind.document_chunks.document_id",
                "documind.document_chunks.chunk_index",
                "documind.document_chunks.sha256",
            ],
            name="fk_embedding_jobs_source_chunk",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["profile_id"],
            ["documind.embedding_profiles.profile_id"],
            name="fk_embedding_jobs_profile",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "chunk_index BETWEEN 1 AND 20000",
            name="valid_chunk_index",
        ),
        CheckConstraint(
            "chunk_sha256 ~ '^[0-9a-f]{64}$'",
            name="valid_chunk_sha256",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="valid_status",
        ),
        CheckConstraint(
            "max_attempts BETWEEN 1 AND 10",
            name="valid_max_attempts",
        ),
        CheckConstraint(
            "attempts >= 0 AND attempts <= max_attempts",
            name="valid_attempts",
        ),
        CheckConstraint(
            "(status = 'queued' AND attempts < max_attempts) OR "
            "(status <> 'queued' AND attempts >= 1)",
            name="valid_attempt_state",
        ),
        CheckConstraint(
            "(status = 'running' AND lease_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL) OR "
            "(status <> 'running' AND lease_token IS NULL "
            "AND lease_expires_at IS NULL)",
            name="valid_lease_state",
        ),
        CheckConstraint(
            "(status IN ('succeeded', 'failed') "
            "AND finished_at IS NOT NULL) OR "
            "(status IN ('queued', 'running') "
            "AND finished_at IS NULL)",
            name="valid_finished_state",
        ),
        CheckConstraint(
            "last_error_code IS NULL OR last_error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
            name="valid_error_code",
        ),
        CheckConstraint(
            "(status <> 'failed' OR last_error_code IS NOT NULL) AND "
            "(status <> 'succeeded' OR last_error_code IS NULL)",
            name="valid_terminal_error",
        ),
        Index(
            "ix_embedding_jobs_claim",
            "profile_id",
            "status",
            "available_at",
            "id",
        ),
        Index(
            "ix_embedding_jobs_lease",
            "profile_id",
            "status",
            "lease_expires_at",
            "id",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    chunk_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    chunk_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    profile_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="queued",
        server_default="queued",
    )

    attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3,
        server_default="3",
    )

    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    lease_token: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )

    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    last_error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
