from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ConversationTurnSource(Base):
    __tablename__ = "conversation_turn_sources"

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "turn_id"],
            [
                "documind.conversation_turns.workspace_id",
                "documind.conversation_turns.id",
            ],
            name="fk_turn_sources_workspace_turn",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            [
                "documind.documents.workspace_id",
                "documind.documents.id",
            ],
            name="fk_turn_sources_workspace_document",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "citation_id ~ '^S([1-9]|1[0-9]|20)$'",
            name="valid_citation_id",
        ),
        CheckConstraint(
            "page_number BETWEEN 1 AND 500",
            name="valid_page_number",
        ),
        CheckConstraint(
            "chunk_index BETWEEN 1 AND 20000",
            name="valid_chunk_index",
        ),
        CheckConstraint(
            "start_char >= 0 AND end_char > start_char AND end_char <= 200000",
            name="valid_offsets",
        ),
        Index(
            "ix_turn_sources_workspace_document",
            "workspace_id",
            "document_id",
            "turn_id",
        ),
        Index(
            "ix_turn_sources_workspace_turn",
            "workspace_id",
            "turn_id",
        ),
    )

    turn_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
    )

    citation_id: Mapped[str] = mapped_column(
        String(3),
        primary_key=True,
    )

    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    page_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    chunk_index: Mapped[int] = mapped_column(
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

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
