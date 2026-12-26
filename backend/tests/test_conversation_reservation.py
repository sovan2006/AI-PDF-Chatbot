import os
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from test_conversation_auth import auth_case as auth_case
from test_conversation_auth import create_owned
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_turn_schema import terminal_values
from test_conversation_turn_source_schema import make_document

from app.db.models import (
    ConversationTurn,
    Document,
    Workspace,
    WorkspaceMember,
)
from app.schemas.conversation import (
    MAX_SEQUENCE_NUMBER,
    ConversationTurnRequest,
)
from app.services.conversation_fingerprint import (
    build_request_fingerprint,
)
from app.services.conversation_reservation import (
    ConversationReservationService,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


@pytest.fixture
def reservation_case(auth_case):
    conversation = create_owned(auth_case)

    return SimpleNamespace(
        auth=auth_case,
        conversation_id=conversation.id,
        service=ConversationReservationService(auth_case.factory),
    )


def make_request(**overrides):
    values = {
        "client_request_id": uuid4(),
        "query": "Explain document retrieval",
    }

    values.update(overrides)

    return ConversationTurnRequest(**values)


def reserve(case, request):
    return case.service.reserve(
        case.auth.owner,
        case.auth.workspace_id,
        case.conversation_id,
        request,
    )


def turn_count(case):
    with case.auth.factory() as session:
        return session.scalar(
            select(func.count())
            .select_from(ConversationTurn)
            .where(ConversationTurn.conversation_id == case.conversation_id)
        )


def expire_lease(case, reservation):
    with case.auth.factory.begin() as session:
        row = session.get(
            ConversationTurn,
            reservation.turn_id,
        )

        row.lease_expires_at = row.created_at + timedelta(microseconds=1)


def complete_turn(case, reservation, status):
    with case.auth.factory.begin() as session:
        session.execute(
            update(ConversationTurn)
            .where(ConversationTurn.id == reservation.turn_id)
            .values(**terminal_values(status))
        )


def test_initial_reservation(reservation_case):
    case = reservation_case
    request = make_request()

    result = reserve(case, request)

    assert result.acquired
    assert result.sequence_number == 1
    assert result.status == "processing"

    with case.auth.factory() as session:
        row = session.get(
            ConversationTurn,
            result.turn_id,
        )

        assert row.request_fingerprint == (build_request_fingerprint(request))

        assert row.lease_token == result.lease_token
        assert row.lease_expires_at > row.created_at
        assert row.response_payload is None


def test_idempotent_processing_replay(reservation_case):
    case = reservation_case
    request = make_request()

    first = reserve(case, request)
    second = reserve(case, request)

    assert second.turn_id == first.turn_id
    assert second.status == "processing"
    assert not second.acquired
    assert second.lease_token is None
    assert turn_count(case) == 1


def test_changed_payload_conflict(reservation_case):
    case = reservation_case
    request = make_request()

    reserve(case, request)

    changed = make_request(
        client_request_id=request.client_request_id,
        query="Different question",
    )

    with pytest.raises(HTTPException) as exc:
        reserve(case, changed)

    assert exc.value.status_code == 409
    assert exc.value.detail == "Client request ID conflict."
    assert turn_count(case) == 1


def test_another_request_blocked_while_processing(
    reservation_case,
):
    case = reservation_case

    reserve(case, make_request())

    with pytest.raises(HTTPException) as exc:
        reserve(case, make_request())

    assert exc.value.status_code == 409
    assert turn_count(case) == 1


@pytest.mark.parametrize(
    "status",
    [
        "answered",
        "insufficient_evidence",
        "failed",
        "redacted",
    ],
)
def test_terminal_turn_replay(reservation_case, status):
    case = reservation_case
    request = make_request()

    first = reserve(case, request)

    complete_turn(case, first, status)

    replay = reserve(case, request)

    assert replay.turn_id == first.turn_id
    assert replay.status == status
    assert not replay.acquired
    assert turn_count(case) == 1


def test_expired_lease_replay(reservation_case):
    case = reservation_case
    request = make_request()

    first = reserve(case, request)

    expire_lease(case, first)

    replay = reserve(case, request)

    assert replay.status == "failed"
    assert not replay.acquired

    with case.auth.factory() as session:
        row = session.get(
            ConversationTurn,
            first.turn_id,
        )

        assert row.error_code == "TURN_LEASE_EXPIRED"
        assert row.lease_token is None


def test_new_request_after_expired_lease(
    reservation_case,
):
    case = reservation_case

    first = reserve(case, make_request())

    expire_lease(case, first)

    second = reserve(case, make_request())

    assert second.acquired
    assert second.sequence_number == 2

    with case.auth.factory() as session:
        old = session.get(
            ConversationTurn,
            first.turn_id,
        )

        assert old.status == "failed"
        assert old.error_code == "TURN_LEASE_EXPIRED"


def test_next_sequence_after_completion(reservation_case):
    case = reservation_case

    first = reserve(case, make_request())
    complete_turn(case, first, "failed")

    second = reserve(case, make_request())

    assert second.sequence_number == 2
    assert second.acquired


def test_sequence_exhaustion(reservation_case):
    case = reservation_case

    first = reserve(case, make_request())
    complete_turn(case, first, "failed")

    with case.auth.factory.begin() as session:
        session.execute(
            update(ConversationTurn)
            .where(ConversationTurn.id == first.turn_id)
            .values(sequence_number=MAX_SEQUENCE_NUMBER)
        )

    with pytest.raises(HTTPException) as exc:
        reserve(case, make_request())

    assert exc.value.status_code == 409

    assert exc.value.detail == "Conversation sequence limit reached."


def test_peer_cannot_reserve_private_turn(
    reservation_case,
):
    case = reservation_case

    with pytest.raises(HTTPException) as exc:
        case.service.reserve(
            case.auth.peer,
            case.auth.workspace_id,
            case.conversation_id,
            make_request(),
        )

    assert exc.value.status_code == 404
    assert turn_count(case) == 0


def test_revoked_user_cannot_reserve(reservation_case):
    case = reservation_case

    with case.auth.factory.begin() as session:
        session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == case.auth.workspace_id,
                WorkspaceMember.user_id == case.auth.owner_id,
            )
        )

    with pytest.raises(HTTPException) as exc:
        reserve(case, make_request())

    assert exc.value.status_code == 404


@pytest.fixture
def reservation_documents(reservation_case):
    case = reservation_case
    foreign_workspace_id = uuid4()
    document_ids = []

    try:
        with case.auth.factory.begin() as session:
            session.add(
                Workspace(
                    id=foreign_workspace_id,
                    name=f"Reservation foreign {foreign_workspace_id}",
                )
            )

            session.flush()

            stored = make_document(
                session,
                case.auth.workspace_id,
            )

            pending = make_document(
                session,
                case.auth.workspace_id,
            )

            pending.status = "pending"

            foreign = make_document(
                session,
                foreign_workspace_id,
            )

            document_ids = [
                stored.id,
                pending.id,
                foreign.id,
            ]

            yield_data = SimpleNamespace(
                stored=stored.id,
                pending=pending.id,
                foreign=foreign.id,
                missing=uuid4(),
            )

        yield yield_data

    finally:
        with case.auth.factory.begin() as session:
            session.execute(delete(Document).where(Document.id.in_(document_ids)))

            session.execute(
                delete(Workspace).where(Workspace.id == foreign_workspace_id)
            )


def test_available_document_filter(
    reservation_case,
    reservation_documents,
):
    case = reservation_case

    result = reserve(
        case,
        make_request(document_ids=[reservation_documents.stored]),
    )

    assert result.acquired

    with case.auth.factory() as session:
        row = session.get(
            ConversationTurn,
            result.turn_id,
        )

        assert row.document_ids == [reservation_documents.stored]


@pytest.mark.parametrize(
    "source",
    ["pending", "foreign", "missing"],
)
def test_unavailable_document_filter_rejected(
    reservation_case,
    reservation_documents,
    source,
):
    case = reservation_case

    with pytest.raises(HTTPException) as exc:
        reserve(
            case,
            make_request(document_ids=[getattr(reservation_documents, source)]),
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Document not found."
    assert turn_count(case) == 0
