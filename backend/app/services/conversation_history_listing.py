"""Secure keyset pagination for conversation turns."""

from collections.abc import Sequence
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Row, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.conversation_turn_source import ConversationTurnSource
from app.db.models.document import Document
from app.schemas.conversation import ConversationTurnListQuery
from app.schemas.conversation_turn import ConversationTurnListResponse
from app.schemas.generation import GenerationResponse
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_auth import conversation_transaction
from app.services.conversation_history import get_conversation_turn
from app.services.conversations import require_owned_conversation


def _lock_page_documents(
    session: Session,
    workspace_id: UUID,
    rows: Sequence[Row],
) -> None:
    """Acquire document locks before any turn row locks."""

    turn_ids = [row.id for row in rows]

    document_ids = set(
        session.scalars(
            select(ConversationTurnSource.document_id).where(
                ConversationTurnSource.workspace_id == workspace_id,
                ConversationTurnSource.turn_id.in_(turn_ids),
            )
        ).all()
    )

    # Include citations from payloads, even if registry entries
    # are missing or inconsistent.
    for row in rows:
        if row.status not in (
            "answered",
            "insufficient_evidence",
        ):
            continue

        try:
            response = GenerationResponse.model_validate(
                row.response_payload,
            )

        except ValidationError:
            # The history service handles permanent redaction.
            continue

        document_ids.update(citation.document_id for citation in response.citations)

    if not document_ids:
        return

    statement = (
        select(Document.id)
        .where(
            Document.workspace_id == workspace_id,
            Document.id.in_(document_ids),
        )
        .order_by(Document.id)
        .with_for_update(read=True)
    )

    # Consume results to acquire the locks.
    session.scalars(statement).all()


def list_conversation_turns(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    query: ConversationTurnListQuery,
) -> ConversationTurnListResponse:
    if not isinstance(query, ConversationTurnListQuery):
        raise ValueError(
            "INVALID_CONVERSATION_TURN_LIST_QUERY",
        )

    require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    statement = select(
        ConversationTurn.id,
        ConversationTurn.sequence_number,
        ConversationTurn.status,
        ConversationTurn.response_payload,
    ).where(
        ConversationTurn.workspace_id == workspace_id,
        ConversationTurn.conversation_id == conversation_id,
    )

    if query.before_sequence is not None:
        statement = statement.where(
            ConversationTurn.sequence_number < query.before_sequence,
        )

    statement = statement.order_by(
        ConversationTurn.sequence_number.desc(),
    ).limit(query.limit + 1)

    rows = session.execute(statement).all()

    has_more = len(rows) > query.limit
    selected = rows[: query.limit]

    if selected:
        _lock_page_documents(
            session,
            workspace_id,
            selected,
        )

    # All projections run inside the same transaction.
    items = tuple(
        get_conversation_turn(
            session,
            user_id,
            workspace_id,
            conversation_id,
            row.id,
        )
        for row in selected
    )

    # Final authorization check before returning the page.
    require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    next_before_sequence = items[-1].sequence_number if has_more else None

    try:
        return ConversationTurnListResponse(
            items=items,
            next_before_sequence=next_before_sequence,
        )

    except ValidationError:
        raise HTTPException(
            status_code=503,
            detail="Conversation history unavailable.",
        ) from None


class ConversationHistoryListingService:
    """Authenticated transaction boundary for paginated history."""

    def __init__(
        self,
        factory: sessionmaker[Session],
    ):
        self._factory = factory

    def list(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        query: ConversationTurnListQuery,
    ) -> ConversationTurnListResponse:
        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            return list_conversation_turns(
                session,
                user_id,
                workspace_id,
                conversation_id,
                query,
            )
