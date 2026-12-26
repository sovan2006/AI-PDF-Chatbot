import os
from threading import Event
from time import monotonic, sleep

import pytest
from sqlalchemy import delete
from test_conversation_auth import auth_case as auth_case
from test_conversation_leases import lease_case as lease_case
from test_conversation_leases import read_turn
from test_conversation_reservation import (
    expire_lease,
)
from test_conversation_reservation import (
    reservation_case as reservation_case,
)
from test_conversation_schema import worker_factory as worker_factory

from app.db.models import WorkspaceMember
from app.services.conversation_heartbeat import (
    ConversationHeartbeat,
    ConversationLeaseLost,
    create_conversation_heartbeat,
)

requires_db = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database tests require explicit opt-in.",
)


def wait_for(predicate, timeout=3):
    deadline = monotonic() + timeout

    while monotonic() < deadline:
        if predicate():
            return

        sleep(0.01)

    pytest.fail("Heartbeat condition timed out.")


def test_initial_renewal_and_clean_shutdown():
    calls = []

    heartbeat = ConversationHeartbeat(lambda: calls.append("renew"))

    with heartbeat:
        assert calls == ["renew"]
        assert not heartbeat.lost

    heartbeat.ensure_active()

    assert not heartbeat._thread.is_alive()
    assert calls == ["renew"]


def test_periodic_renewal():
    calls = []
    renewed = Event()

    def renew():
        calls.append("renew")

        if len(calls) >= 2:
            renewed.set()

    heartbeat = ConversationHeartbeat(
        renew,
        interval_seconds=0.02,
    )

    with heartbeat:
        assert renewed.wait(timeout=2)

    heartbeat.ensure_active()

    assert len(calls) >= 2
    assert not heartbeat._thread.is_alive()


def test_initial_renewal_failure_is_sanitized():
    def fail():
        raise RuntimeError("private database credentials")

    heartbeat = ConversationHeartbeat(fail)

    with pytest.raises(
        ConversationLeaseLost,
        match="^CONVERSATION_LEASE_LOST$",
    ):
        with heartbeat:
            pytest.fail("Inference must not begin.")

    assert heartbeat.lost


def test_periodic_renewal_failure():
    calls = []

    def renew():
        calls.append("renew")

        if len(calls) > 1:
            raise RuntimeError("private worker error")

    heartbeat = ConversationHeartbeat(
        renew,
        interval_seconds=0.02,
    )

    with heartbeat:
        wait_for(lambda: heartbeat.lost)

    with pytest.raises(
        ConversationLeaseLost,
        match="^CONVERSATION_LEASE_LOST$",
    ):
        heartbeat.ensure_active()


def test_maximum_duration_enforced():
    heartbeat = ConversationHeartbeat(
        lambda: None,
        interval_seconds=0.1,
        max_duration_seconds=0.04,
    )

    with heartbeat:
        wait_for(lambda: heartbeat.lost)

    with pytest.raises(ConversationLeaseLost):
        heartbeat.ensure_active()


def test_slow_initial_renewal_rejected():
    def renew():
        sleep(0.05)

    heartbeat = ConversationHeartbeat(
        renew,
        max_duration_seconds=0.01,
    )

    with pytest.raises(ConversationLeaseLost):
        with heartbeat:
            pytest.fail("Deadline was exceeded.")

    assert heartbeat.lost


def test_shutdown_timeout_marks_lease_lost():
    entered = Event()
    release = Event()
    calls = []

    def renew():
        calls.append("renew")

        if len(calls) > 1:
            entered.set()
            release.wait(timeout=3)

    heartbeat = ConversationHeartbeat(
        renew,
        interval_seconds=0.02,
        join_timeout_seconds=0.02,
    )

    try:
        with heartbeat:
            assert entered.wait(timeout=2)

        assert heartbeat.lost

        with pytest.raises(ConversationLeaseLost):
            heartbeat.ensure_active()

    finally:
        release.set()
        heartbeat._thread.join(timeout=3)

    assert not heartbeat._thread.is_alive()


def test_heartbeat_cannot_restart():
    heartbeat = ConversationHeartbeat(lambda: None)

    with heartbeat:
        pass

    with pytest.raises(
        RuntimeError,
        match="^CONVERSATION_HEARTBEAT_ALREADY_STARTED$",
    ):
        with heartbeat:
            pytest.fail("Heartbeat cannot restart.")


def test_unstarted_heartbeat_is_not_active():
    heartbeat = ConversationHeartbeat(lambda: None)

    with pytest.raises(ConversationLeaseLost):
        heartbeat.ensure_active()


def test_body_exception_preserved():
    heartbeat = ConversationHeartbeat(lambda: None)

    with pytest.raises(
        ValueError,
        match="^generation failed$",
    ):
        with heartbeat:
            raise ValueError("generation failed")

    assert not heartbeat._thread.is_alive()


def test_thread_start_failure_is_sanitized(monkeypatch):
    heartbeat = ConversationHeartbeat(lambda: None)

    def fail():
        raise RuntimeError("private thread failure")

    monkeypatch.setattr(
        heartbeat._thread,
        "start",
        fail,
    )

    with pytest.raises(
        ConversationLeaseLost,
        match="^CONVERSATION_LEASE_LOST$",
    ):
        with heartbeat:
            pytest.fail("Thread startup failed.")

    assert heartbeat.lost


@pytest.mark.parametrize(
    "configuration",
    [
        {"interval_seconds": 0},
        {"interval_seconds": 61},
        {"interval_seconds": True},
        {"interval_seconds": float("nan")},
        {"max_duration_seconds": 0},
        {"max_duration_seconds": 601},
        {"max_duration_seconds": float("inf")},
        {"join_timeout_seconds": 0},
        {"join_timeout_seconds": 11},
        {"join_timeout_seconds": "invalid"},
    ],
)
def test_invalid_configuration(configuration):
    with pytest.raises(
        ValueError,
        match="^INVALID_CONVERSATION_HEARTBEAT_CONFIGURATION$",
    ):
        ConversationHeartbeat(
            lambda: None,
            **configuration,
        )


def test_invalid_renewal_callable():
    with pytest.raises(
        ValueError,
        match="^INVALID_CONVERSATION_HEARTBEAT_CONFIGURATION$",
    ):
        ConversationHeartbeat(None)


def build_live_heartbeat(
    lease_case,
    **configuration,
):
    case, reservation, service = lease_case

    return create_conversation_heartbeat(
        service,
        case.auth.owner,
        case.auth.workspace_id,
        case.conversation_id,
        reservation.turn_id,
        reservation.lease_token,
        **configuration,
    )


@requires_db
def test_real_postgresql_lease_renewal(lease_case):
    case, reservation, _ = lease_case

    heartbeat = build_live_heartbeat(
        lease_case,
        interval_seconds=0.05,
    )

    with heartbeat:
        initial = read_turn(
            case,
            reservation.turn_id,
        ).lease_expires_at

        wait_for(
            lambda: (
                read_turn(
                    case,
                    reservation.turn_id,
                ).lease_expires_at
                > initial
            )
        )

    heartbeat.ensure_active()

    turn = read_turn(
        case,
        reservation.turn_id,
    )

    assert turn.status == "processing"
    assert turn.lease_token == reservation.lease_token
    assert not heartbeat._thread.is_alive()


@requires_db
def test_real_membership_revocation_detected(lease_case):
    case, reservation, _ = lease_case

    heartbeat = build_live_heartbeat(
        lease_case,
        interval_seconds=0.05,
    )

    with heartbeat:
        with case.auth.factory.begin() as session:
            session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == case.auth.workspace_id,
                    WorkspaceMember.user_id == case.auth.owner_id,
                )
            )

        wait_for(lambda: heartbeat.lost)

    with pytest.raises(ConversationLeaseLost):
        heartbeat.ensure_active()

    turn = read_turn(
        case,
        reservation.turn_id,
    )

    assert turn.status == "processing"


@requires_db
def test_real_expired_lease_rejected(lease_case):
    case, reservation, _ = lease_case

    expire_lease(case, reservation)

    heartbeat = build_live_heartbeat(
        lease_case,
        interval_seconds=0.05,
    )

    with pytest.raises(ConversationLeaseLost):
        with heartbeat:
            pytest.fail("Expired worker cannot start.")

    assert heartbeat.lost
