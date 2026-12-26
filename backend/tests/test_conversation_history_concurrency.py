import os
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, update
from test_conversation_auth import auth_case as auth_case
from test_conversation_completion import complete
from test_conversation_completion import completion_case as completion_case
from test_conversation_completion_concurrency import run_race
from test_conversation_history import history
from test_conversation_history_listing import read_page
from test_conversation_reservation import (
    make_request,
    reserve,
)
from test_conversation_reservation import reservation_case as reservation_case
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_sources import (
    SOURCE_TEXT,
    make_response,
)
from test_conversation_sources import source_case as source_case
from test_retrieval_dense import create_document
from test_retrieval_sparse import add_sparse_chunk

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.document import Document
from app.schemas.conversation import ConversationTurnListQuery
from app.services.conversation_completion import (
    ConversationCompletionService,
)
from app.services.conversation_history import (
    get_conversation_turn,
)
from app.services.conversation_history_listing import (
    list_conversation_turns,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="PostgreSQL integration tests disabled",
)


def prepare_history(case, mode):
    complete(
        case,
        make_response(case.source),
    )

    if mode == "page":
        append_answer(case, case.source)


def append_answer(case, source):
    reservation_case = case.reservation_case
    auth = reservation_case.auth

    reservation = reserve(
        reservation_case,
        make_request(query="Another grounded question"),
    )

    ConversationCompletionService(auth.factory).complete(
        auth.owner,
        auth.workspace_id,
        reservation_case.conversation_id,
        reservation.turn_id,
        reservation.lease_token,
        make_response(source),
    )

    return reservation


def read_in_transaction(session, case, mode):
    reservation_case = case.reservation_case
    auth = reservation_case.auth

    if mode == "single":
        return (
            get_conversation_turn(
                session,
                auth.owner_id,
                auth.workspace_id,
                reservation_case.conversation_id,
                case.reservation.turn_id,
            ),
        )

    return list_conversation_turns(
        session,
        auth.owner_id,
        auth.workspace_id,
        reservation_case.conversation_id,
        ConversationTurnListQuery(limit=20),
    ).items


def read_committed(case, mode):
    if mode == "single":
        return (history(case),)

    return read_page(case.reservation_case).items


def remove_document(session, case, removal):
    condition = (
        Document.id == case.source.document_id,
        Document.workspace_id == case.source.workspace_id,
    )

    if removal == "delete":
        session.execute(delete(Document).where(*condition))

    else:
        session.execute(update(Document).where(*condition).values(status="deleting"))


def assert_answered(items, mode):
    assert len(items) == (1 if mode == "single" else 2)

    for item in items:
        assert item.status == "answered"
        assert item.response is not None
        assert item.response.claims
        assert item.response.citations


def assert_redacted(items, mode, removal):
    assert len(items) == (1 if mode == "single" else 2)

    expected_error = "SOURCE_DELETED" if removal == "delete" else "SOURCE_UNAVAILABLE"

    for item in items:
        assert item.status == "redacted"
        assert item.response is None
        assert item.error_code == expected_error


@pytest.mark.parametrize("mode", ["single", "page"])
@pytest.mark.parametrize(
    "removal",
    ["delete", "mark_deleting"],
)
def test_history_commits_before_source_removal(
    completion_case,
    mode,
    removal,
):
    case = completion_case

    prepare_history(case, mode)

    observed = []

    def first(session):
        observed.extend(
            read_in_transaction(
                session,
                case,
                mode,
            )
        )

    def second(session):
        remove_document(
            session,
            case,
            removal,
        )

    assert (
        run_race(
            case,
            first,
            second,
        )
        is None
    )

    # The initial read was valid before deletion committed.
    assert_answered(observed, mode)

    # All later reads must return redacted history.
    assert_redacted(
        read_committed(case, mode),
        mode,
        removal,
    )


@pytest.mark.parametrize("mode", ["single", "page"])
@pytest.mark.parametrize(
    "removal",
    ["delete", "mark_deleting"],
)
def test_source_removal_commits_before_history(
    completion_case,
    mode,
    removal,
):
    case = completion_case

    prepare_history(case, mode)

    observed = []

    def first(session):
        remove_document(
            session,
            case,
            removal,
        )

    def second(session):
        observed.extend(
            read_in_transaction(
                session,
                case,
                mode,
            )
        )

    assert (
        run_race(
            case,
            first,
            second,
        )
        is None
    )

    assert_redacted(
        observed,
        mode,
        removal,
    )

    assert_redacted(
        read_committed(case, mode),
        mode,
        removal,
    )


@pytest.mark.parametrize("mode", ["single", "page"])
@pytest.mark.parametrize(
    "removal",
    ["delete", "mark_deleting"],
)
def test_source_removal_rollback_preserves_history(
    completion_case,
    mode,
    removal,
):
    case = completion_case

    prepare_history(case, mode)

    observed = []

    def first(session):
        remove_document(
            session,
            case,
            removal,
        )

    def second(session):
        observed.extend(
            read_in_transaction(
                session,
                case,
                mode,
            )
        )

    assert (
        run_race(
            case,
            first,
            second,
            commit_first=False,
        )
        is None
    )

    assert_answered(observed, mode)

    assert_answered(
        read_committed(case, mode),
        mode,
    )


def test_page_locks_documents_before_turns(
    completion_case,
):
    case = completion_case

    complete(
        case,
        make_response(case.source),
    )

    # Create a second synthetic source in the same workspace.
    with case.source.factory.begin() as session:
        document = create_document(
            session,
            workspace_id=case.source.workspace_id,
        )

        add_sparse_chunk(
            session,
            document,
            1,
            SOURCE_TEXT,
        )

        second_document_id = document.id
        second_filename = document.original_filename

    try:
        source = SimpleNamespace(
            **vars(case.source),
        )

        source.document_id = second_document_id
        source.filename = second_filename

        newest = append_answer(
            case,
            source,
        )

        observed = []
        first_sessions = []

        def first(session):
            first_sessions.append(session)

            remove_document(
                session,
                case,
                "delete",
            )

        def second(session):
            observed.extend(
                read_in_transaction(
                    session,
                    case,
                    "page",
                )
            )

        def before_release(*args, **kwargs):
            # The history reader is blocked on the older source.
            # It must not already hold the newest turn's row lock.
            first_session = first_sessions[0]

            locked_id = first_session.scalar(
                select(ConversationTurn.id)
                .where(
                    ConversationTurn.id == newest.turn_id,
                    ConversationTurn.workspace_id == case.source.workspace_id,
                )
                .with_for_update(nowait=True)
            )

            assert locked_id == newest.turn_id

        assert (
            run_race(
                case,
                first,
                second,
                before_release=before_release,
            )
            is None
        )

        assert len(observed) == 2

        assert observed[0].id == newest.turn_id
        assert observed[0].status == "answered"
        assert observed[0].response is not None

        assert observed[1].id == case.reservation.turn_id
        assert observed[1].status == "redacted"
        assert observed[1].response is None
        assert observed[1].error_code == "SOURCE_DELETED"

    finally:
        # Cleanup only the synthetic document created above.
        with case.source.factory.begin() as session:
            session.execute(
                delete(Document).where(
                    Document.id == second_document_id,
                    Document.workspace_id == case.source.workspace_id,
                )
            )
