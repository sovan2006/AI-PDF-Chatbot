from datetime import datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models.conversation_turn import ConversationTurn
from app.schemas.conversation_turn import FAILED_ERROR_CODES
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_auth import conversation_transaction
from app.services.conversation_reservation import TURN_LEASE_SECONDS
from app.services.conversations import require_owned_conversation

WORKER_FAILURE_CODES = FAILED_ERROR_CODES - {"TURN_LEASE_EXPIRED"}


def lock_active_turn(
    session: Session,
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    lease_token: UUID,
) -> tuple[ConversationTurn, datetime]:
    """Internal helper. Caller must first authorize and lock the conversation."""

    turn = session.execute(
        select(ConversationTurn)
        .where(
            ConversationTurn.id == turn_id,
            ConversationTurn.workspace_id == workspace_id,
            ConversationTurn.conversation_id == conversation_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()

    if turn is None:
        raise HTTPException(
            status_code=404,
            detail="Conversation turn not found.",
        )

    now = session.execute(select(func.clock_timestamp())).scalar_one()

    if (
        turn.status != "processing"
        or turn.lease_token != lease_token
        or turn.lease_expires_at is None
        or turn.lease_expires_at <= now
    ):
        raise HTTPException(
            status_code=409,
            detail="Conversation turn lease unavailable.",
        )

    return turn, now


def renew_turn_lease(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    lease_token: UUID,
) -> datetime:
    require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    turn, now = lock_active_turn(
        session,
        workspace_id,
        conversation_id,
        turn_id,
        lease_token,
    )

    turn.lease_expires_at = max(
        turn.lease_expires_at,
        now + timedelta(seconds=TURN_LEASE_SECONDS),
    )

    session.flush()

    return turn.lease_expires_at


def fail_turn(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    lease_token: UUID,
    error_code: str,
) -> None:
    if not isinstance(error_code, str) or error_code not in WORKER_FAILURE_CODES:
        raise ValueError("INVALID_TURN_FAILURE_CODE")

    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    turn, now = lock_active_turn(
        session,
        workspace_id,
        conversation_id,
        turn_id,
        lease_token,
    )

    turn.status = "failed"
    turn.response_payload = None
    turn.error_code = error_code
    turn.completed_at = now
    turn.lease_token = None
    turn.lease_expires_at = None

    conversation.updated_at = max(
        conversation.updated_at,
        now,
    )

    session.flush()


class ConversationLeaseService:
    def __init__(
        self,
        factory: sessionmaker[Session],
    ) -> None:
        self._factory = factory

    def renew(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        turn_id: UUID,
        lease_token: UUID,
    ) -> datetime:
        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            return renew_turn_lease(
                session,
                user_id,
                workspace_id,
                conversation_id,
                turn_id,
                lease_token,
            )

    def fail(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        turn_id: UUID,
        lease_token: UUID,
        error_code: str,
    ) -> None:
        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            fail_turn(
                session,
                user_id,
                workspace_id,
                conversation_id,
                turn_id,
                lease_token,
                error_code,
            )
