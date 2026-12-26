from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from test_conversation_schema import conversation_db as conversation_db
from test_conversation_schema import make_conversation
from test_conversation_schema import worker_factory as worker_factory

from app.db.models import Conversation, ConversationTurn, Workspace

pytestmark = pytest.mark.skipif(
    __import__("os").getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


@pytest.fixture
def turn_case(conversation_db):
    session, workspace_id, _ = conversation_db
    conversation = make_conversation(conversation_db)

    return session, workspace_id, conversation.id


def make_turn(case, **overrides):
    session, workspace_id, conversation_id = case

    now = datetime.now(UTC)

    values = {
        "workspace_id": workspace_id,
        "conversation_id": conversation_id,
        "client_request_id": uuid4(),
        "request_fingerprint": "a" * 64,
        "sequence_number": 1,
        "question": "What improves document retrieval?",
        "status": "processing",
        "lease_token": uuid4(),
        "lease_expires_at": now + timedelta(seconds=120),
        "created_at": now - timedelta(seconds=5),
    }

    values.update(overrides)

    turn = ConversationTurn(**values)

    session.add(turn)
    session.flush()

    return turn


def terminal_values(status):
    values = {
        "status": status,
        "lease_token": None,
        "lease_expires_at": None,
        "completed_at": datetime.now(UTC),
        "response_payload": None,
        "error_code": None,
    }

    if status in {"answered", "insufficient_evidence"}:
        values["response_payload"] = {
            "status": status,
            "claims": [],
            "citations": [],
        }

    elif status == "redacted":
        values["error_code"] = "SOURCE_DELETED"

    else:
        values["error_code"] = "GENERATION_FAILED"

    return values


def test_processing_turn_creation(turn_case):
    turn = make_turn(turn_case)

    assert turn.id is not None
    assert turn.sequence_number == 1
    assert turn.status == "processing"
    assert turn.lease_token is not None
    assert turn.completed_at is None
    assert turn.response_payload is None


@pytest.mark.parametrize(
    "status",
    [
        "answered",
        "insufficient_evidence",
        "failed",
        "redacted",
    ],
)
def test_terminal_states(turn_case, status):
    turn = make_turn(
        turn_case,
        **terminal_values(status),
    )

    assert turn.status == status
    assert turn.lease_token is None
    assert turn.completed_at is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"sequence_number": 0},
        {"question": ""},
        {"question": "   "},
        {"question": " Leading question"},
        {"question": "Invalid\nquestion"},
        {"question": "A" * 4001},
        {"answer_language": "fr"},
        {"top_k": 0},
        {"top_k": 21},
        {"document_ids": []},
        {"document_ids": [None]},
        {"document_ids": [uuid4() for _ in range(51)]},
        {"request_fingerprint": "z" * 64},
        {"status": "unknown"},
        {"lease_token": None},
        {"lease_expires_at": None},
        {"response_payload": {}},
        {"error_code": "GENERATION_FAILED"},
        {"completed_at": datetime.now(UTC)},
        {
            "lease_expires_at": datetime.now(UTC) - timedelta(hours=1),
        },
    ],
)
def test_invalid_processing_state(turn_case, overrides):
    with pytest.raises(IntegrityError):
        make_turn(turn_case, **overrides)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        [],
        {"status": "answered"},
        {
            "status": "failed",
            "claims": [],
            "citations": [],
        },
        {
            "status": "answered",
            "claims": {},
            "citations": [],
        },
        {
            "status": "answered",
            "claims": [],
            "citations": [],
            "oversized": "A" * 131073,
        },
    ],
)
def test_invalid_response_payload(turn_case, payload):
    values = terminal_values("answered")
    values["response_payload"] = payload

    with pytest.raises(IntegrityError):
        make_turn(turn_case, **values)


def test_workspace_mismatch(turn_case):
    session, _, _ = turn_case

    foreign_workspace = Workspace(
        id=uuid4(),
        name="Foreign conversation test",
    )

    session.add(foreign_workspace)
    session.flush()

    with pytest.raises(IntegrityError):
        make_turn(
            turn_case,
            workspace_id=foreign_workspace.id,
        )


def test_duplicate_request(turn_case):
    first = make_turn(
        turn_case,
        **terminal_values("failed"),
    )

    with pytest.raises(IntegrityError):
        make_turn(
            turn_case,
            sequence_number=2,
            client_request_id=first.client_request_id,
        )


def test_duplicate_sequence(turn_case):
    make_turn(
        turn_case,
        **terminal_values("failed"),
    )

    with pytest.raises(IntegrityError):
        make_turn(turn_case, sequence_number=1)


def test_only_one_processing_turn(turn_case):
    make_turn(turn_case)

    with pytest.raises(IntegrityError):
        make_turn(turn_case, sequence_number=2)


def test_next_turn_after_completion(turn_case):
    session, _, _ = turn_case

    first = make_turn(turn_case)

    session.execute(
        update(ConversationTurn)
        .where(ConversationTurn.id == first.id)
        .values(**terminal_values("failed"))
    )

    session.flush()

    second = make_turn(
        turn_case,
        sequence_number=2,
    )

    assert second.status == "processing"
    assert second.sequence_number == 2


def test_conversation_deletion_cascades(turn_case):
    session, _, conversation_id = turn_case

    turn = make_turn(turn_case)
    turn_id = turn.id

    session.execute(delete(Conversation).where(Conversation.id == conversation_id))

    result = session.scalar(
        select(ConversationTurn.id).where(ConversationTurn.id == turn_id)
    )

    assert result is None
