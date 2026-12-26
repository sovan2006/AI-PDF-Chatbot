import json
from uuid import UUID

from fastapi import HTTPException
from pydantic_core import PydanticSerializationError
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.conversation_turn_source import (
    ConversationTurnSource,
)
from app.schemas.generation import GenerationResponse
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_auth import conversation_transaction
from app.services.conversation_leases import lock_active_turn
from app.services.conversation_sources import validate_answer_sources
from app.services.conversations import require_owned_conversation

MAX_RESPONSE_PAYLOAD_BYTES = 131072


def prepare_response(
    response: GenerationResponse,
) -> GenerationResponse:
    if not isinstance(response, GenerationResponse):
        raise ValueError("INVALID_GENERATION_RESPONSE")

    try:
        return GenerationResponse.model_validate(
            response.model_dump(
                mode="python",
                exclude={"answer"},
                warnings=False,
            )
        )

    except (
        ValueError,
        TypeError,
        PydanticSerializationError,
    ):
        raise ValueError("INVALID_GENERATION_RESPONSE") from None


def complete_turn(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    lease_token: UUID,
    response: GenerationResponse,
) -> None:
    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    # Read the lease and filter without locking the turn yet.
    # Documents must be locked before the final turn row lock.
    snapshot = session.execute(
        select(
            ConversationTurn.document_ids,
            ConversationTurn.status,
            ConversationTurn.lease_token,
            (ConversationTurn.lease_expires_at > func.clock_timestamp()).label(
                "active"
            ),
        ).where(
            ConversationTurn.id == turn_id,
            ConversationTurn.workspace_id == workspace_id,
            ConversationTurn.conversation_id == conversation_id,
        )
    ).one_or_none()

    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail="Conversation turn not found.",
        )

    if (
        snapshot.status != "processing"
        or snapshot.lease_token != lease_token
        or not snapshot.active
    ):
        raise HTTPException(
            status_code=409,
            detail="Conversation turn lease unavailable.",
        )

    response = prepare_response(response)

    payload = response.model_dump(
        mode="json",
        exclude={"answer"},
    )

    # Match the database's JSONB byte-size constraint exactly.
    payload_size = session.execute(
        text("SELECT octet_length(CAST(CAST(:payload AS jsonb) AS text))"),
        {
            "payload": json.dumps(
                payload,
                ensure_ascii=False,
            )
        },
    ).scalar_one()

    if payload_size > MAX_RESPONSE_PAYLOAD_BYTES:
        raise ValueError("GENERATION_RESPONSE_TOO_LARGE")

    validate_answer_sources(
        session,
        workspace_id,
        response,
        document_ids=snapshot.document_ids,
    )

    # Final lease check after all source locks are acquired.
    turn, now = lock_active_turn(
        session,
        workspace_id,
        conversation_id,
        turn_id,
        lease_token,
    )

    turn.status = response.status
    turn.response_payload = payload
    turn.completed_at = now
    turn.error_code = None
    turn.lease_token = None
    turn.lease_expires_at = None

    conversation.updated_at = max(
        conversation.updated_at,
        now,
    )

    # Source registry trigger requires an answered turn.
    session.flush()

    for citation in response.citations:
        session.add(
            ConversationTurnSource(
                turn_id=turn.id,
                citation_id=citation.citation_id,
                workspace_id=workspace_id,
                document_id=citation.document_id,
                page_number=citation.page_number,
                chunk_index=citation.chunk_index,
                start_char=citation.start_char,
                end_char=citation.end_char,
            )
        )

    session.flush()


class ConversationCompletionService:
    def __init__(
        self,
        factory: sessionmaker[Session],
    ) -> None:
        self._factory = factory

    def complete(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        turn_id: UUID,
        lease_token: UUID,
        response: GenerationResponse,
    ) -> None:
        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            complete_turn(
                session,
                user_id,
                workspace_id,
                conversation_id,
                turn_id,
                lease_token,
                response,
            )
