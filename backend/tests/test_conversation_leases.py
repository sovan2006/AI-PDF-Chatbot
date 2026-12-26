from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from test_conversation_auth import auth_case as auth_case
from test_conversation_reservation import (
    expire_lease,
    make_request,
    reserve,
)
from test_conversation_reservation import (
    reservation_case as reservation_case,
)
from test_conversation_schema import worker_factory as worker_factory

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.workspace_member import WorkspaceMember
from app.services.conversation_leases import (
    ConversationLeaseService,
    fail_turn,
)


@pytest.fixture
def lease_case(reservation_case):
    case = reservation_case
    reservation = reserve(case, make_request())

    return (
        case,
        reservation,
        ConversationLeaseService(case.auth.factory),
    )


def read_turn(case, turn_id):
    with case.auth.factory() as session:
        turn = session.get(ConversationTurn, turn_id)
        assert turn is not None
        return turn


def renew(case, reservation, service, **overrides):
    arguments = {
        "identity": case.auth.owner,
        "workspace_id": case.auth.workspace_id,
        "conversation_id": case.conversation_id,
        "turn_id": reservation.turn_id,
        "lease_token": reservation.lease_token,
    }

    arguments.update(overrides)

    return service.renew(**arguments)


def fail(case, reservation, service, **overrides):
    arguments = {
        "identity": case.auth.owner,
        "workspace_id": case.auth.workspace_id,
        "conversation_id": case.conversation_id,
        "turn_id": reservation.turn_id,
        "lease_token": reservation.lease_token,
        "error_code": "GENERATION_FAILED",
    }

    arguments.update(overrides)

    return service.fail(**arguments)


def test_renew_active_lease(lease_case):
    case, reservation, service = lease_case

    before = read_turn(case, reservation.turn_id)

    expires = renew(case, reservation, service)

    after = read_turn(case, reservation.turn_id)

    assert expires >= before.lease_expires_at
    assert after.lease_expires_at == expires
    assert after.lease_token == reservation.lease_token
    assert after.status == "processing"
    assert after.completed_at is None


def test_renew_never_shortens_lease(lease_case):
    case, reservation, service = lease_case

    with case.auth.factory.begin() as session:
        turn = session.get(
            ConversationTurn,
            reservation.turn_id,
        )

        turn.lease_expires_at += timedelta(seconds=60)
        expected = turn.lease_expires_at

    expires = renew(case, reservation, service)

    assert expires == expected


@pytest.mark.parametrize("operation", [renew, fail])
def test_wrong_token_rejected(lease_case, operation):
    case, reservation, service = lease_case

    with pytest.raises(HTTPException) as exc:
        operation(
            case,
            reservation,
            service,
            lease_token=uuid4(),
        )

    assert exc.value.status_code == 409

    turn = read_turn(case, reservation.turn_id)
    assert turn.status == "processing"
    assert turn.lease_token == reservation.lease_token


@pytest.mark.parametrize("operation", [renew, fail])
def test_expired_lease_rejected(lease_case, operation):
    case, reservation, service = lease_case

    expire_lease(case, reservation)

    with pytest.raises(HTTPException) as exc:
        operation(case, reservation, service)

    assert exc.value.status_code == 409

    turn = read_turn(case, reservation.turn_id)
    assert turn.status == "processing"


@pytest.mark.parametrize(
    "error_code",
    [
        "GENERATION_FAILED",
        "GENERATION_UNAVAILABLE",
        "GENERATION_TIMEOUT",
        "SOURCE_UNAVAILABLE",
    ],
)
def test_worker_failure_persisted(lease_case, error_code):
    case, reservation, service = lease_case

    fail(
        case,
        reservation,
        service,
        error_code=error_code,
    )

    turn = read_turn(case, reservation.turn_id)

    assert turn.status == "failed"
    assert turn.error_code == error_code
    assert turn.completed_at >= turn.created_at
    assert turn.response_payload is None
    assert turn.lease_token is None
    assert turn.lease_expires_at is None


@pytest.mark.parametrize(
    "error_code",
    [
        "private provider exception",
        "SOURCE_DELETED",
        "TURN_LEASE_EXPIRED",
        None,
        [],
    ],
)
def test_invalid_failure_code_rejected(
    lease_case,
    error_code,
):
    case, reservation, service = lease_case

    with pytest.raises(
        ValueError,
        match="^INVALID_TURN_FAILURE_CODE$",
    ):
        fail(
            case,
            reservation,
            service,
            error_code=error_code,
        )

    turn = read_turn(case, reservation.turn_id)
    assert turn.status == "processing"


@pytest.mark.parametrize("operation", [renew, fail])
def test_terminal_turn_cannot_change(lease_case, operation):
    case, reservation, service = lease_case

    fail(case, reservation, service)

    before = read_turn(case, reservation.turn_id)

    with pytest.raises(HTTPException) as exc:
        operation(case, reservation, service)

    assert exc.value.status_code == 409

    after = read_turn(case, reservation.turn_id)

    assert after.status == "failed"
    assert after.completed_at == before.completed_at
    assert after.error_code == before.error_code


def test_unknown_turn_rejected(lease_case):
    case, reservation, service = lease_case

    with pytest.raises(HTTPException) as exc:
        renew(
            case,
            reservation,
            service,
            turn_id=uuid4(),
        )

    assert exc.value.status_code == 404


@pytest.mark.parametrize("operation", [renew, fail])
def test_peer_cannot_manage_lease(lease_case, operation):
    case, reservation, service = lease_case

    with pytest.raises(HTTPException) as exc:
        operation(
            case,
            reservation,
            service,
            identity=case.auth.peer,
        )

    assert exc.value.status_code == 404

    turn = read_turn(case, reservation.turn_id)
    assert turn.status == "processing"


@pytest.mark.parametrize("operation", [renew, fail])
def test_revoked_membership_rejected(
    lease_case,
    operation,
):
    case, reservation, service = lease_case

    with case.auth.factory.begin() as session:
        session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == case.auth.workspace_id,
                WorkspaceMember.user_id == case.auth.owner_id,
            )
        )

    with pytest.raises(HTTPException) as exc:
        operation(case, reservation, service)

    assert exc.value.status_code in {403, 404}

    turn = read_turn(case, reservation.turn_id)
    assert turn.status == "processing"


def test_failure_transaction_rollback(lease_case):
    case, reservation, _ = lease_case

    with pytest.raises(RuntimeError, match="rollback"):
        with case.auth.factory.begin() as session:
            fail_turn(
                session,
                case.auth.owner_id,
                case.auth.workspace_id,
                case.conversation_id,
                reservation.turn_id,
                reservation.lease_token,
                "GENERATION_FAILED",
            )

            raise RuntimeError("rollback")

    turn = read_turn(case, reservation.turn_id)

    assert turn.status == "processing"
    assert turn.error_code is None
    assert turn.completed_at is None
    assert turn.lease_token == reservation.lease_token


def test_stale_worker_cannot_modify_replacement_turn(
    lease_case,
):
    case, original, service = lease_case

    expire_lease(case, original)

    replacement = reserve(case, make_request())

    assert replacement.acquired

    with pytest.raises(HTTPException) as exc:
        fail(
            case,
            original,
            service,
            turn_id=replacement.turn_id,
        )

    assert exc.value.status_code == 409

    turn = read_turn(case, replacement.turn_id)

    assert turn.status == "processing"
    assert turn.lease_token == replacement.lease_token
