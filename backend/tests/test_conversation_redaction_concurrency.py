import os
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError
from test_conversation_redaction import (
    assert_redacted,
    change_document_status,
    remove_document,
    source_ids,
    turn_snapshot,
)
from test_conversation_schema import make_conversation
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_turn_schema import make_turn, terminal_values
from test_conversation_turn_source_schema import (
    make_document,
    make_source,
)

from app.db.models import (
    Conversation,
    ConversationTurn,
    Document,
    User,
    Workspace,
    WorkspaceMember,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


@pytest.fixture
def committed_case(worker_factory):
    workspace_id = uuid4()
    user_id = uuid4()

    try:
        with worker_factory.begin() as session:
            session.add(
                User(
                    id=user_id,
                    auth_issuer="https://identity.example/",
                    auth_subject=f"redaction-concurrency-{user_id}",
                )
            )

            session.add(
                Workspace(
                    id=workspace_id,
                    name=f"Redaction concurrency test {workspace_id}",
                )
            )

            session.flush()

            session.add(
                WorkspaceMember(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role="owner",
                )
            )

            session.flush()

            conversation = make_conversation((session, workspace_id, user_id))

            turn = make_turn((session, workspace_id, conversation.id))

            document = make_document(
                session,
                workspace_id,
            )

            case = (
                workspace_id,
                turn.id,
                document.id,
            )

        yield case

    finally:
        with worker_factory.begin() as session:
            session.execute(
                delete(Conversation).where(Conversation.workspace_id == workspace_id)
            )

            session.execute(
                delete(Document).where(Document.workspace_id == workspace_id)
            )

            session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id
                )
            )

            session.execute(delete(Workspace).where(Workspace.id == workspace_id))

            session.execute(delete(User).where(User.id == user_id))


def prepare_transaction(session):
    session.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))

    session.execute(text("SET LOCAL lock_timeout = '8s'"))

    session.execute(text("SET LOCAL statement_timeout = '12s'"))

    return session.scalar(text("SELECT pg_backend_pid()"))


def finalize_answer(session, case):
    workspace_id, turn_id, document_id = case

    result = session.execute(
        update(ConversationTurn)
        .where(
            ConversationTurn.id == turn_id,
            ConversationTurn.workspace_id == workspace_id,
            ConversationTurn.status == "processing",
        )
        .values(**terminal_values("answered"))
    )

    assert result.rowcount == 1

    make_source(
        (
            session,
            workspace_id,
            turn_id,
            document_id,
        )
    )


def make_unavailable(session, case, operation):
    _, _, document_id = case

    if operation == "delete":
        remove_document(session, document_id)
    else:
        change_document_status(session, document_id, "deleting")


def run_second_transaction(factory, ready, operation):
    try:
        with factory.begin() as session:
            pid = prepare_transaction(session)
            ready.put(pid)

            operation(session)

        return "committed"

    except IntegrityError as error:
        if "CONVERSATION_SOURCE_UNAVAILABLE" in str(error):
            return "source_unavailable"

        raise


def wait_until_blocked(
    session,
    first_pid,
    second_pid,
    future,
):
    deadline = monotonic() + 4

    while monotonic() < deadline:
        blockers = session.scalar(
            text("SELECT pg_blocking_pids(:pid)"),
            {"pid": second_pid},
        )

        if first_pid in blockers:
            return

        if future.done():
            pytest.fail(
                f"Second transaction completed before blocking: {future.result()}"
            )

        sleep(0.025)

    pytest.fail("Expected PostgreSQL row lock was not observed")


def run_race(
    factory,
    first_operation,
    second_operation,
    *,
    commit_first,
):
    ready = Queue()

    with ThreadPoolExecutor(max_workers=1) as executor:
        with factory() as first_session:
            first_pid = prepare_transaction(first_session)

            first_operation(first_session)

            future = executor.submit(
                run_second_transaction,
                factory,
                ready,
                second_operation,
            )

            second_pid = ready.get(timeout=5)

            assert first_pid != second_pid

            wait_until_blocked(
                first_session,
                first_pid,
                second_pid,
                future,
            )

            if commit_first:
                first_session.commit()
            else:
                first_session.rollback()

        return future.result(timeout=15)


@pytest.mark.parametrize("operation", ["delete", "update"])
@pytest.mark.parametrize("commit_answer", [True, False])
def test_document_removal_waits_for_answer(
    worker_factory,
    committed_case,
    operation,
    commit_answer,
):
    _, turn_id, _ = committed_case

    result = run_race(
        worker_factory,
        lambda session: finalize_answer(session, committed_case),
        lambda session: make_unavailable(session, committed_case, operation),
        commit_first=commit_answer,
    )

    assert result == "committed"

    with worker_factory() as session:
        if commit_answer:
            reason = "SOURCE_DELETED" if operation == "delete" else "SOURCE_UNAVAILABLE"

            assert_redacted(session, turn_id, reason)

        else:
            snapshot = turn_snapshot(session, turn_id)

            assert snapshot["status"] == "processing"
            assert snapshot["response_payload"] is None
            assert source_ids(session, turn_id) == set()


@pytest.mark.parametrize("operation", ["delete", "update"])
@pytest.mark.parametrize("commit_removal", [True, False])
def test_answer_waits_for_document_removal(
    worker_factory,
    committed_case,
    operation,
    commit_removal,
):
    _, turn_id, document_id = committed_case

    result = run_race(
        worker_factory,
        lambda session: make_unavailable(session, committed_case, operation),
        lambda session: finalize_answer(session, committed_case),
        commit_first=commit_removal,
    )

    with worker_factory() as session:
        snapshot = turn_snapshot(session, turn_id)

        if commit_removal:
            assert result == "source_unavailable"

            assert snapshot["status"] == "processing"
            assert snapshot["response_payload"] is None
            assert source_ids(session, turn_id) == set()

        else:
            assert result == "committed"

            assert snapshot["status"] == "answered"
            assert snapshot["response_payload"] is not None
            assert source_ids(session, turn_id) == {"S1"}

            assert (
                session.scalar(
                    select(Document.status).where(Document.id == document_id)
                )
                == "stored"
            )
