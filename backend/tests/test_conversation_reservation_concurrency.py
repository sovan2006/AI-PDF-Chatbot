from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

from fastapi import HTTPException
from sqlalchemy import text
from test_conversation_auth import auth_case as auth_case
from test_conversation_reservation import (
    expire_lease,
    make_request,
    reserve,
    turn_count,
)
from test_conversation_reservation import (
    reservation_case as reservation_case,
)
from test_conversation_schema import worker_factory as worker_factory

from app.services.conversation_reservation import reserve_turn


def run_reservation_race(
    case,
    first_request,
    second_request,
    *,
    commit_first=True,
):
    factory = case.auth.factory
    second_pid = Queue()

    def attempt(session, request):
        return reserve_turn(
            session,
            case.auth.owner_id,
            case.auth.workspace_id,
            case.conversation_id,
            request,
        )

    def second_transaction():
        try:
            with factory.begin() as session:
                session.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
                session.execute(text("SET LOCAL lock_timeout = '8s'"))
                session.execute(text("SET LOCAL statement_timeout = '12s'"))

                second_pid.put(
                    session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                )

                return attempt(session, second_request)

        except HTTPException as exc:
            return exc

    with ThreadPoolExecutor(max_workers=1) as executor:
        with factory.begin() as session:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
            session.execute(text("SET LOCAL statement_timeout = '12s'"))

            first_pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()

            first = attempt(session, first_request)
            future = executor.submit(second_transaction)
            other_pid = second_pid.get(timeout=3)

            assert first_pid != other_pid

            deadline = monotonic() + 3
            blocked = False

            while monotonic() < deadline:
                blockers = session.execute(
                    text("SELECT pg_blocking_pids(:pid)"),
                    {"pid": other_pid},
                ).scalar_one()

                if first_pid in blockers:
                    blocked = True
                    break

                sleep(0.02)

            assert blocked, "Concurrent database lock not observed"

            if not commit_first:
                session.rollback()

        second = future.result(timeout=12)

    return first, second


def test_identical_requests_acquire_only_one_lease(
    reservation_case,
):
    case = reservation_case
    request = make_request()

    first, second = run_reservation_race(
        case,
        request,
        request,
    )

    assert first.acquired
    assert not second.acquired

    assert first.turn_id == second.turn_id
    assert first.sequence_number == second.sequence_number == 1

    assert first.lease_token is not None
    assert second.lease_token is None

    assert turn_count(case) == 1


def test_different_requests_cannot_process_simultaneously(
    reservation_case,
):
    case = reservation_case

    first, second = run_reservation_race(
        case,
        make_request(),
        make_request(),
    )

    assert first.acquired
    assert isinstance(second, HTTPException)
    assert second.status_code == 409
    assert turn_count(case) == 1


def test_same_request_id_with_different_payload_conflicts(
    reservation_case,
):
    case = reservation_case

    request = make_request()

    changed = make_request(
        client_request_id=request.client_request_id,
        query="Explain a different topic",
    )

    first, second = run_reservation_race(
        case,
        request,
        changed,
    )

    assert first.acquired
    assert isinstance(second, HTTPException)
    assert second.status_code == 409
    assert turn_count(case) == 1


def test_rolled_back_reservation_does_not_block_retry(
    reservation_case,
):
    case = reservation_case
    request = make_request()

    first, second = run_reservation_race(
        case,
        request,
        request,
        commit_first=False,
    )

    assert first.acquired
    assert second.acquired

    assert first.turn_id != second.turn_id
    assert first.lease_token != second.lease_token

    assert second.sequence_number == 1
    assert turn_count(case) == 1

    replay = reserve(case, request)

    assert not replay.acquired
    assert replay.turn_id == second.turn_id


def test_concurrent_recovery_after_expired_lease(
    reservation_case,
):
    case = reservation_case

    original_request = make_request()
    original = reserve(case, original_request)

    expire_lease(case, original)

    new_request = make_request()

    first, second = run_reservation_race(
        case,
        new_request,
        new_request,
    )

    assert first.acquired
    assert not second.acquired

    assert first.turn_id == second.turn_id
    assert first.sequence_number == 2
    assert turn_count(case) == 2

    expired = reserve(case, original_request)

    assert expired.status == "failed"
    assert not expired.acquired
