from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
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
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ConversationTurn(Base):
    __tablename__ = "conversation_turns"

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "conversation_id"],
            [
                "documind.conversations.workspace_id",
                "documind.conversations.id",
            ],
            name="fk_conversation_turns_conversation_workspace",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "conversation_id",
            "sequence_number",
            name="uq_conversation_turns_sequence",
        ),
        UniqueConstraint(
            "conversation_id",
            "client_request_id",
            name="uq_conversation_turns_request",
        ),
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_conversation_turns_workspace_turn",
        ),
        CheckConstraint(
            "sequence_number > 0",
            name="positive_sequence",
        ),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name="valid_request_fingerprint",
        ),
        CheckConstraint(
            "char_length(question) BETWEEN 1 AND 4000 "
            "AND question = btrim(question) "
            "AND question !~ '[[:cntrl:]]'",
            name="valid_question",
        ),
        CheckConstraint(
            "answer_language IN ('auto', 'en', 'bn', 'hi')",
            name="valid_answer_language",
        ),
        CheckConstraint(
            "top_k IS NULL OR top_k BETWEEN 1 AND 20",
            name="valid_top_k",
        ),
        CheckConstraint(
            "document_ids IS NULL OR ("
            "cardinality(document_ids) BETWEEN 1 AND 50 "
            "AND array_position(document_ids, NULL) IS NULL)",
            name="valid_document_filter",
        ),
        CheckConstraint(
            "status IN ("
            "'processing', 'answered', 'insufficient_evidence', "
            "'failed', 'redacted')",
            name="valid_status",
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
            name="valid_error_code",
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= created_at",
            name="valid_completion_timestamp",
        ),
        CheckConstraint(
            "lease_expires_at IS NULL OR lease_expires_at > created_at",
            name="valid_lease_timestamp",
        ),
        CheckConstraint(
            "("
            "status = 'processing' "
            "AND lease_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL "
            "AND completed_at IS NULL "
            "AND response_payload IS NULL "
            "AND error_code IS NULL"
            ") OR ("
            "status IN ('answered', 'insufficient_evidence') "
            "AND lease_token IS NULL "
            "AND lease_expires_at IS NULL "
            "AND completed_at IS NOT NULL "
            "AND response_payload IS NOT NULL "
            "AND error_code IS NULL"
            ") OR ("
            "status IN ('failed', 'redacted') "
            "AND lease_token IS NULL "
            "AND lease_expires_at IS NULL "
            "AND completed_at IS NOT NULL "
            "AND response_payload IS NULL "
            "AND error_code IS NOT NULL"
            ")",
            name="valid_state",
        ),
        CheckConstraint(
            "response_payload IS NULL OR COALESCE(("
            "jsonb_typeof(response_payload) = 'object' "
            "AND response_payload ->> 'status' = status "
            "AND jsonb_typeof(response_payload -> 'claims') = 'array' "
            "AND jsonb_typeof(response_payload -> 'citations') = 'array' "
            "AND octet_length(response_payload::text) <= 131072"
            "), false)",
            name="valid_response_payload",
        ),
        Index(
            "ix_conversation_turns_workspace_conversation",
            "workspace_id",
            "conversation_id",
        ),
        Index(
            "uq_conversation_turns_active_processing",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'processing'"),
        ),
        Index(
            "ix_conversation_turns_expired_leases",
            "lease_expires_at",
            postgresql_where=text("status = 'processing'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    conversation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    client_request_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    request_fingerprint: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    sequence_number: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    question: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    answer_language: Mapped[str] = mapped_column(
        String(4),
        nullable=False,
        default="auto",
        server_default="auto",
    )

    top_k: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    document_ids: Mapped[list[UUID] | None] = mapped_column(
        ARRAY(Uuid(as_uuid=True)),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="processing",
        server_default="processing",
    )

    response_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    lease_token: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )

    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
