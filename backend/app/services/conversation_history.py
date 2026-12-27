"""Authorization-aware retrieval of persisted conversation turns."""

from copy import deepcopy
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.conversation_turn_source import ConversationTurnSource
from app.schemas.conversation import ConversationTurnRequest
from app.schemas.conversation_turn import ConversationTurnResponse
from app.schemas.generation import GenerationResponse
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_auth import conversation_transaction
from app.services.conversation_fingerprint import build_request_fingerprint
from app.services.conversation_sources import (
    ConversationSourceUnavailable,
    validate_answer_sources,
)
from app.services.conversations import require_owned_conversation


def _load_turn(
    session: Session,
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    *,
    lock: bool = False,
) -> ConversationTurn:
    statement = (
        select(ConversationTurn)
        .where(
            ConversationTurn.id == turn_id,
            ConversationTurn.workspace_id == workspace_id,
            ConversationTurn.conversation_id == conversation_id,
        )
        .execution_options(populate_existing=True)
    )

    if lock:
        statement = statement.with_for_update()

    turn = session.execute(statement).scalar_one_or_none()

    if turn is None:
        raise HTTPException(
            status_code=404,
            detail="Conversation turn not found.",
        )

    return turn


def _validate_stored_response(
    session: Session,
    turn: ConversationTurn,
) -> GenerationResponse | None:
    try:
        response = GenerationResponse.model_validate(
            turn.response_payload,
        )

        if response.status != turn.status:
            return None

        validate_answer_sources(
            session,
            turn.workspace_id,
            response,
            document_ids=turn.document_ids,
        )

        return response

    except (ValidationError, ConversationSourceUnavailable):
        return None


def _source_registry_matches(
    session: Session,
    turn: ConversationTurn,
    response: GenerationResponse,
) -> bool:
    expected = {
        (
            citation.citation_id,
            citation.document_id,
            citation.page_number,
            citation.chunk_index,
            citation.start_char,
            citation.end_char,
        )
        for citation in response.citations
    }

    statement = (
        select(
            ConversationTurnSource.citation_id,
            ConversationTurnSource.document_id,
            ConversationTurnSource.page_number,
            ConversationTurnSource.chunk_index,
            ConversationTurnSource.start_char,
            ConversationTurnSource.end_char,
        )
        .where(
            ConversationTurnSource.workspace_id == turn.workspace_id,
            ConversationTurnSource.turn_id == turn.id,
        )
        .with_for_update(read=True)
    )

    actual = {tuple(row) for row in session.execute(statement)}

    return actual == expected


def _redact_turn(
    session: Session,
    turn: ConversationTurn,
) -> None:
    turn.status = "redacted"
    turn.response_payload = None
    turn.error_code = "SOURCE_UNAVAILABLE"
    turn.lease_token = None
    turn.lease_expires_at = None

    session.execute(
        delete(ConversationTurnSource).where(
            ConversationTurnSource.workspace_id == turn.workspace_id,
            ConversationTurnSource.turn_id == turn.id,
        )
    )

    session.flush()


def _project_turn(
    turn: ConversationTurn,
    response: GenerationResponse | None,
) -> ConversationTurnResponse:
    try:
        return ConversationTurnResponse(
            id=turn.id,
            workspace_id=turn.workspace_id,
            conversation_id=turn.conversation_id,
            client_request_id=turn.client_request_id,
            sequence_number=turn.sequence_number,
            question=turn.question,
            answer_language=turn.answer_language,
            status=turn.status,
            response=response,
            error_code=turn.error_code,
            created_at=turn.created_at,
            completed_at=turn.completed_at,
        )

    except ValidationError:
        raise HTTPException(
            status_code=503,
            detail="Conversation history unavailable.",
        ) from None


def get_conversation_turn(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
) -> ConversationTurnResponse:
    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    # Read initially without acquiring a turn row lock.
    snapshot = _load_turn(
        session,
        workspace_id,
        conversation_id,
        turn_id,
    )

    original_payload = deepcopy(snapshot.response_payload)
    original_filter = deepcopy(snapshot.document_ids)

    response = None

    # Acquire source locks before acquiring the turn lock.
    if snapshot.status in ("answered", "insufficient_evidence"):
        response = _validate_stored_response(
            session,
            snapshot,
        )

    # Reload the current state after source validation.
    turn = _load_turn(
        session,
        workspace_id,
        conversation_id,
        turn_id,
        lock=True,
    )

    if turn.status in ("answered", "insufficient_evidence"):
        if (
            response is None
            or response.status != turn.status
            or turn.response_payload != original_payload
            or turn.document_ids != original_filter
            or not _source_registry_matches(
                session,
                turn,
                response,
            )
        ):
            _redact_turn(session, turn)
            response = None

    else:
        response = None

    # Recover an expired processing turn without generating again.
    if turn.status == "processing":
        now = session.scalar(select(func.clock_timestamp()))

        if turn.lease_expires_at <= now:
            turn.status = "failed"
            turn.error_code = "TURN_LEASE_EXPIRED"
            turn.completed_at = now
            turn.lease_token = None
            turn.lease_expires_at = None

            conversation.updated_at = max(
                conversation.updated_at,
                now,
            )

            session.flush()

    return _project_turn(turn, response)


class ConversationHistoryService:
    """Authenticated transaction boundary for turn history."""

    def __init__(self, factory: sessionmaker[Session]):
        self._factory = factory

    def get(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        turn_id: UUID,
    ) -> ConversationTurnResponse:
        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            return get_conversation_turn(
                session,
                user_id,
                workspace_id,
                conversation_id,
                turn_id,
            )

    def find_by_request(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        request: ConversationTurnRequest,
    ) -> ConversationTurnResponse | None:
        """Return an existing turn for an idempotent replay, or None.

        Raises 409 if client_request_id exists with a different fingerprint.
        """

        fingerprint = build_request_fingerprint(request)

        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            require_owned_conversation(
                session,
                user_id,
                workspace_id,
                conversation_id,
                lock_for_write=True,
            )

            existing = session.execute(
                select(
                    ConversationTurn.id,
                    ConversationTurn.request_fingerprint,
                )
                .where(
                    ConversationTurn.workspace_id == workspace_id,
                    ConversationTurn.conversation_id == conversation_id,
                    ConversationTurn.client_request_id == request.client_request_id,
                )
                .execution_options(populate_existing=True)
            ).one_or_none()

            if existing is None:
                now = session.scalar(select(func.clock_timestamp()))
                has_active = session.scalar(
                    select(ConversationTurn.id).where(
                        ConversationTurn.workspace_id == workspace_id,
                        ConversationTurn.conversation_id == conversation_id,
                        ConversationTurn.status == "processing",
                        ConversationTurn.lease_expires_at > now,
                    )
                )
                if has_active is not None:
                    raise HTTPException(
                        status_code=409,
                        detail="Conversation already processing a turn.",
                    )
                return None

            if existing.request_fingerprint != fingerprint:
                raise HTTPException(
                    status_code=409,
                    detail="Client request ID conflict.",
                )

            return get_conversation_turn(
                session,
                user_id,
                workspace_id,
                conversation_id,
                existing.id,
            )
