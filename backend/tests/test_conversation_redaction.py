import os

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from test_conversation_schema import conversation_db as conversation_db
from test_conversation_schema import make_conversation
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_turn_schema import make_turn, terminal_values
from test_conversation_turn_schema import turn_case as turn_case
from test_conversation_turn_source_schema import (
    make_document,
    make_foreign_workspace,
    make_source,
)
from test_conversation_turn_source_schema import source_case as source_case

from app.db.models import (
    ConversationTurn,
    ConversationTurnSource,
    Document,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


def turn_snapshot(session, turn_id):
    return (
        session.execute(
            select(
                ConversationTurn.status,
                ConversationTurn.response_payload,
                ConversationTurn.error_code,
                ConversationTurn.question,
                ConversationTurn.completed_at,
                ConversationTurn.lease_token,
                ConversationTurn.lease_expires_at,
            ).where(ConversationTurn.id == turn_id)
        )
        .mappings()
        .one()
    )


def source_ids(session, turn_id):
    return set(
        session.scalars(
            select(ConversationTurnSource.citation_id).where(
                ConversationTurnSource.turn_id == turn_id
            )
        ).all()
    )


def change_document_status(session, document_id, status):
    session.execute(
        update(Document).where(Document.id == document_id).values(status=status)
    )


def remove_document(session, document_id):
    session.execute(delete(Document).where(Document.id == document_id))


def assert_redacted(session, turn_id, reason):
    snapshot = turn_snapshot(session, turn_id)

    assert snapshot["status"] == "redacted"
    assert snapshot["response_payload"] is None
    assert snapshot["error_code"] == reason
    assert snapshot["lease_token"] is None
    assert snapshot["lease_expires_at"] is None
    assert snapshot["completed_at"] is not None
    assert source_ids(session, turn_id) == set()

    return snapshot


def test_document_delete_redacts_answer(source_case):
    session, _, turn_id, document_id = source_case

    payload = {
        "status": "answered",
        "claims": [
            {
                "text": "Synthetic confidential answer",
            }
        ],
        "citations": [{"citation_id": "S1"}],
    }

    session.execute(
        update(ConversationTurn)
        .where(ConversationTurn.id == turn_id)
        .values(response_payload=payload)
    )

    make_source(source_case)

    before = turn_snapshot(session, turn_id)

    assert before["response_payload"] == payload

    remove_document(session, document_id)

    after = assert_redacted(session, turn_id, "SOURCE_DELETED")

    assert after["question"] == before["question"]
    assert after["completed_at"] == before["completed_at"]


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_unavailable_document_redacts_answer(
    source_case,
    status,
):
    session, _, turn_id, document_id = source_case

    make_source(source_case)

    change_document_status(session, document_id, status)

    assert_redacted(session, turn_id, "SOURCE_UNAVAILABLE")


def test_redaction_removes_all_citations(source_case):
    session, workspace_id, turn_id, document_id = source_case

    second_document = make_document(session, workspace_id)

    make_source(source_case)

    make_source(
        source_case,
        citation_id="S2",
        document_id=second_document.id,
    )

    assert source_ids(session, turn_id) == {"S1", "S2"}

    remove_document(session, document_id)

    assert_redacted(session, turn_id, "SOURCE_DELETED")

    assert (
        session.scalar(select(Document.id).where(Document.id == second_document.id))
        == second_document.id
    )


def test_all_affected_turns_redacted(
    source_case,
    turn_case,
):
    session, _, turn_id, document_id = source_case

    second_turn = make_turn(
        turn_case,
        sequence_number=2,
        **terminal_values("answered"),
    )

    make_source(source_case)

    make_source(
        source_case,
        turn_id=second_turn.id,
    )

    remove_document(session, document_id)

    assert_redacted(session, turn_id, "SOURCE_DELETED")

    assert_redacted(
        session,
        second_turn.id,
        "SOURCE_DELETED",
    )


def test_unrelated_document_does_not_redact(source_case):
    session, workspace_id, turn_id, _ = source_case

    make_source(source_case)

    unrelated = make_document(session, workspace_id)

    remove_document(session, unrelated.id)

    assert turn_snapshot(session, turn_id)["status"] == "answered"
    assert source_ids(session, turn_id) == {"S1"}


def test_redaction_isolated_between_workspaces(
    source_case,
    conversation_db,
):
    session, _, turn_id, document_id = source_case
    _, _, user_id = conversation_db

    make_source(source_case)

    foreign_workspace = make_foreign_workspace(conversation_db)

    foreign_conversation = make_conversation((session, foreign_workspace.id, user_id))

    foreign_turn = make_turn(
        (
            session,
            foreign_workspace.id,
            foreign_conversation.id,
        ),
        **terminal_values("answered"),
    )

    foreign_document = make_document(
        session,
        foreign_workspace.id,
    )

    make_source(
        (
            session,
            foreign_workspace.id,
            foreign_turn.id,
            foreign_document.id,
        )
    )

    remove_document(session, document_id)

    assert_redacted(session, turn_id, "SOURCE_DELETED")

    assert turn_snapshot(session, foreign_turn.id)["status"] == "answered"

    assert source_ids(session, foreign_turn.id) == {"S1"}


@pytest.mark.parametrize("operation", ["delete", "update"])
def test_redaction_transaction_rollback(
    source_case,
    operation,
):
    session, _, turn_id, document_id = source_case

    make_source(source_case)

    before = turn_snapshot(session, turn_id)

    with session.begin_nested() as savepoint:
        if operation == "delete":
            remove_document(session, document_id)
            reason = "SOURCE_DELETED"
        else:
            change_document_status(session, document_id, "deleting")
            reason = "SOURCE_UNAVAILABLE"

        assert_redacted(session, turn_id, reason)

        savepoint.rollback()

    assert turn_snapshot(session, turn_id) == before
    assert source_ids(session, turn_id) == {"S1"}

    assert (
        session.scalar(select(Document.status).where(Document.id == document_id))
        == "stored"
    )


def test_stored_document_update_preserves_answer(source_case):
    session, _, turn_id, document_id = source_case

    make_source(source_case)

    session.execute(
        update(Document)
        .where(Document.id == document_id)
        .values(
            status="stored",
            original_filename="renamed-test.pdf",
        )
    )

    assert turn_snapshot(session, turn_id)["status"] == "answered"
    assert source_ids(session, turn_id) == {"S1"}


def test_restoring_document_does_not_restore_answer(source_case):
    session, _, turn_id, document_id = source_case

    make_source(source_case)

    change_document_status(session, document_id, "failed")

    change_document_status(session, document_id, "stored")

    assert_redacted(session, turn_id, "SOURCE_UNAVAILABLE")


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_guard_rejects_unavailable_document(
    source_case,
    status,
):
    session, _, _, document_id = source_case

    change_document_status(session, document_id, status)

    with (
        pytest.raises(
            IntegrityError,
            match="CONVERSATION_SOURCE_UNAVAILABLE",
        ),
        session.begin_nested(),
    ):
        make_source(source_case)


@pytest.mark.parametrize(
    "status",
    [
        "processing",
        "insufficient_evidence",
        "failed",
        "redacted",
    ],
)
def test_guard_rejects_non_answered_turn(
    source_case,
    turn_case,
    status,
):
    session = source_case[0]

    overrides = {} if status == "processing" else terminal_values(status)

    turn = make_turn(
        turn_case,
        sequence_number=2,
        **overrides,
    )

    with (
        pytest.raises(
            IntegrityError,
            match="CONVERSATION_SOURCE_INVALID_TURN",
        ),
        session.begin_nested(),
    ):
        make_source(
            source_case,
            turn_id=turn.id,
        )


def test_source_metadata_is_immutable(source_case):
    session, _, turn_id, _ = source_case

    make_source(source_case)

    with (
        pytest.raises(
            IntegrityError,
            match="CONVERSATION_SOURCE_IMMUTABLE",
        ),
        session.begin_nested(),
    ):
        session.execute(
            update(ConversationTurnSource)
            .where(ConversationTurnSource.turn_id == turn_id)
            .values(page_number=2)
        )

    assert source_ids(session, turn_id) == {"S1"}
