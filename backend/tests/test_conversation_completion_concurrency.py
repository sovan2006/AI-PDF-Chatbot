from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from test_conversation_auth import auth_case as auth_case
from test_conversation_completion import (
    assert_processing,
    complete_in_transaction,
    get_sources,
    get_turn,
)
from test_conversation_completion import (
    completion_case as completion_case,
)
from test_conversation_reservation import (
    reservation_case as reservation_case,
)
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_sources import SOURCE_TEXT, make_response
from test_conversation_sources import source_case as source_case

from app.db.models import Document, DocumentPage
from app.db.models.conversation_turn import ConversationTurn
from app.services.conversation_sources import (
    ConversationSourceUnavailable,
)


def prepare_transaction(session):
    session.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))

    session.execute(text("SET LOCAL lock_timeout = '10s'"))

    session.execute(text("SET LOCAL statement_timeout = '15s'"))

    return session.execute(text("SELECT pg_backend_pid()")).scalar_one()


def run_race(
    case,
    first_operation,
    second_operation,
    *,
    commit_first=True,
    before_release=None,
):
    factory = case.source.factory
    second_pid = Queue()

    def run_second():
        try:
            with factory.begin() as session:
                second_pid.put(prepare_transaction(session))

                second_operation(session)

        except (
            HTTPException,
            ConversationSourceUnavailable,
        ) as exc:
            return exc

        return None

    with ThreadPoolExecutor(max_workers=1) as executor:
        with factory.begin() as first_session:
            first_pid = prepare_transaction(first_session)

            first_operation(first_session)

            future = executor.submit(run_second)

            other_pid = second_pid.get(timeout=3)

            assert first_pid != other_pid

            deadline = monotonic() + 3

            while monotonic() < deadline:
                blockers = first_session.execute(
                    text("SELECT pg_blocking_pids(:pid)"),
                    {"pid": other_pid},
                ).scalar_one()

                if first_pid in blockers:
                    break

                sleep(0.02)

            else:
                pytest.fail("Expected PostgreSQL blocking was not observed.")

            if before_release is not None:
                before_release(first_session)

            if not commit_first:
                first_session.rollback()

        return future.result(timeout=15)


def finish(session, case):
    complete_in_transaction(
        session,
        case,
        make_response(case.source),
    )


def make_document_unavailable(
    session,
    case,
    operation,
):
    if operation == "delete":
        session.execute(delete(Document).where(Document.id == case.source.document_id))

    else:
        session.execute(
            update(Document)
            .where(Document.id == case.source.document_id)
            .values(status="deleting")
        )


@pytest.mark.parametrize(
    "operation",
    ["delete", "mark_deleting"],
)
def test_completion_commits_before_document_removal(
    completion_case,
    operation,
):
    case = completion_case

    result = run_race(
        case,
        lambda session: finish(session, case),
        lambda session: make_document_unavailable(
            session,
            case,
            operation,
        ),
    )

    assert result is None

    turn = get_turn(case)

    assert turn.status == "redacted"
    assert turn.response_payload is None
    assert turn.lease_token is None
    assert turn.lease_expires_at is None
    assert turn.completed_at is not None

    expected_error = "SOURCE_DELETED" if operation == "delete" else "SOURCE_UNAVAILABLE"

    assert turn.error_code == expected_error
    assert get_sources(case) == []


@pytest.mark.parametrize(
    "operation",
    ["delete", "mark_deleting"],
)
def test_document_removal_commits_before_completion(
    completion_case,
    operation,
):
    case = completion_case

    result = run_race(
        case,
        lambda session: make_document_unavailable(
            session,
            case,
            operation,
        ),
        lambda session: finish(session, case),
    )

    assert isinstance(
        result,
        ConversationSourceUnavailable,
    )

    assert str(result) == "SOURCE_UNAVAILABLE"

    assert_processing(case)


@pytest.mark.parametrize(
    "operation",
    ["delete", "mark_deleting"],
)
def test_document_removal_rollback_allows_completion(
    completion_case,
    operation,
):
    case = completion_case

    result = run_race(
        case,
        lambda session: make_document_unavailable(
            session,
            case,
            operation,
        ),
        lambda session: finish(session, case),
        commit_first=False,
    )

    assert result is None

    turn = get_turn(case)

    assert turn.status == "answered"
    assert turn.response_payload is not None
    assert len(get_sources(case)) == 1


@pytest.mark.parametrize(
    "operation",
    ["delete", "mark_deleting"],
)
def test_completion_rollback_leaves_no_answer(
    completion_case,
    operation,
):
    case = completion_case

    result = run_race(
        case,
        lambda session: finish(session, case),
        lambda session: make_document_unavailable(
            session,
            case,
            operation,
        ),
        commit_first=False,
    )

    assert result is None

    assert_processing(case)


def test_concurrent_completion_only_one_wins(
    completion_case,
):
    case = completion_case

    result = run_race(
        case,
        lambda session: finish(session, case),
        lambda session: finish(session, case),
    )

    assert isinstance(result, HTTPException)

    assert result.status_code == 409

    turn = get_turn(case)

    assert turn.status == "answered"
    assert turn.response_payload is not None
    assert len(get_sources(case)) == 1


def test_page_change_during_completion_rejected(
    completion_case,
):
    case = completion_case

    def change_page(session):
        session.execute(
            update(DocumentPage)
            .where(
                DocumentPage.document_id == case.source.document_id,
                DocumentPage.page_number == 1,
            )
            .values(normalized_text="X" * len(SOURCE_TEXT))
        )

    result = run_race(
        case,
        change_page,
        lambda session: finish(session, case),
    )

    assert isinstance(
        result,
        ConversationSourceUnavailable,
    )

    assert_processing(case)


def test_lease_expires_while_waiting_for_source(
    completion_case,
):
    case = completion_case

    with case.source.factory.begin() as session:
        expiry = session.execute(
            update(ConversationTurn)
            .where(ConversationTurn.id == case.reservation.turn_id)
            .values(
                lease_expires_at=(
                    func.clock_timestamp() + text("interval '4 seconds'")
                ),
            )
            .returning(ConversationTurn.lease_expires_at)
        ).scalar_one()

    def lock_document(session):
        session.execute(
            select(Document.id)
            .where(Document.id == case.source.document_id)
            .with_for_update()
        ).scalar_one()

    def wait_for_expiry(session):
        deadline = monotonic() + 6

        while monotonic() < deadline:
            now = session.execute(select(func.clock_timestamp())).scalar_one()

            if now >= expiry:
                return

            sleep(0.025)

        pytest.fail("The worker lease did not expire as expected.")

    result = run_race(
        case,
        lock_document,
        lambda session: finish(session, case),
        before_release=wait_for_expiry,
    )

    assert isinstance(result, HTTPException)
    assert result.status_code == 409

    assert_processing(case)
