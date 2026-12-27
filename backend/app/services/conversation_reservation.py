from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import ConversationTurn, Document
from app.schemas.conversation import (
    MAX_SEQUENCE_NUMBER,
    ConversationTurnRequest,
)
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_auth import conversation_transaction
from app.services.conversation_fingerprint import (
    build_request_fingerprint,
)
from app.services.conversations import require_owned_conversation

TURN_LEASE_SECONDS = 180


@dataclass(frozen=True, slots=True)
class TurnReservation:
    turn_id: UUID
    sequence_number: int
    status: str

    lease_token: UUID | None = field(
        default=None,
        repr=False,
    )

    @property
    def acquired(self) -> bool:
        return self.lease_token is not None


def _validate_document_filter(
    session: Session,
    workspace_id: UUID,
    document_ids: tuple[UUID, ...] | None,
) -> None:
    if document_ids is None:
        return

    available = set(
        session.scalars(
            select(Document.id).where(
                Document.workspace_id == workspace_id,
                Document.id.in_(document_ids),
                Document.status == "stored",
            )
        ).all()
    )

    if available != set(document_ids):
        raise HTTPException(
            status_code=404,
            detail="Document not found.",
        )


def reserve_turn(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    request: ConversationTurnRequest,
) -> TurnReservation:
    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    fingerprint = build_request_fingerprint(request)

    scope = (
        ConversationTurn.workspace_id == workspace_id,
        ConversationTurn.conversation_id == conversation_id,
    )

    now = session.execute(select(func.clock_timestamp())).scalar_one()

    active = session.scalars(
        select(ConversationTurn)
        .where(
            *scope,
            ConversationTurn.status == "processing",
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()

    if (
        active is not None
        and active.lease_expires_at is not None
        and active.lease_expires_at <= now
    ):
        active.status = "failed"
        active.error_code = "TURN_LEASE_EXPIRED"
        active.completed_at = now
        active.lease_token = None
        active.lease_expires_at = None

        conversation.updated_at = max(
            conversation.updated_at,
            now,
        )

        session.flush()

        active = None

    existing = session.scalars(
        select(ConversationTurn)
        .where(
            *scope,
            ConversationTurn.client_request_id == request.client_request_id,
        )
        .execution_options(populate_existing=True)
    ).one_or_none()

    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise HTTPException(
                status_code=409,
                detail="Client request ID conflict.",
            )

        return TurnReservation(
            turn_id=existing.id,
            sequence_number=existing.sequence_number,
            status=existing.status,
        )

    if active is not None:
        raise HTTPException(
            status_code=409,
            detail="Conversation already processing a turn.",
        )

    _validate_document_filter(
        session,
        workspace_id,
        request.document_ids,
    )

    last_sequence = (
        session.scalar(select(func.max(ConversationTurn.sequence_number)).where(*scope))
        or 0
    )

    if last_sequence >= MAX_SEQUENCE_NUMBER:
        raise HTTPException(
            status_code=409,
            detail="Conversation sequence limit reached.",
        )

    lease_token = uuid4()

    turn = ConversationTurn(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        client_request_id=request.client_request_id,
        request_fingerprint=fingerprint,
        sequence_number=last_sequence + 1,
        question=request.query,
        answer_language=request.answer_language,
        top_k=request.top_k,
        document_ids=(
            sorted(request.document_ids) if request.document_ids is not None else None
        ),
        status="processing",
        lease_token=lease_token,
        lease_expires_at=(now + timedelta(seconds=TURN_LEASE_SECONDS)),
        created_at=now,
    )

    conversation.updated_at = max(
        conversation.updated_at,
        now,
    )

    session.add(turn)
    session.flush()

    return TurnReservation(
        turn_id=turn.id,
        sequence_number=turn.sequence_number,
        status="processing",
        lease_token=lease_token,
    )


class ConversationReservationService:
    def __init__(
        self,
        factory: sessionmaker[Session],
    ) -> None:
        self._factory = factory

    def reserve(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        request: ConversationTurnRequest,
    ) -> TurnReservation:
        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            return reserve_turn(
                session,
                user_id,
                workspace_id,
                conversation_id,
                request,
            )
