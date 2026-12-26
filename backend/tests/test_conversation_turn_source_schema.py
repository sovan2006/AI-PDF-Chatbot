import os
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError
from test_conversation_schema import conversation_db as conversation_db
from test_conversation_schema import make_conversation
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_turn_schema import make_turn, terminal_values
from test_conversation_turn_schema import turn_case as turn_case

from app.db.models import (
    Conversation,
    ConversationTurn,
    ConversationTurnSource,
    Document,
    Workspace,
    WorkspaceMember,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


def make_document(session, workspace_id):
    document_id = uuid4()

    document = Document(
        id=document_id,
        workspace_id=workspace_id,
        original_filename="citation-test.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        sha256=uuid4().hex + uuid4().hex,
        storage_key=f"tests/{document_id}.pdf",
        status="stored",
    )

    session.add(document)
    session.flush()

    return document


@pytest.fixture
def source_case(turn_case):
    session, workspace_id, _ = turn_case

    turn = make_turn(
        turn_case,
        **terminal_values("answered"),
    )

    document = make_document(session, workspace_id)

    return session, workspace_id, turn.id, document.id


def source_values(case, **overrides):
    _, workspace_id, turn_id, document_id = case

    values = {
        "workspace_id": workspace_id,
        "turn_id": turn_id,
        "document_id": document_id,
        "citation_id": "S1",
        "page_number": 1,
        "chunk_index": 1,
        "start_char": 0,
        "end_char": 100,
    }

    values.update(overrides)

    return values


def make_source(case, **overrides):
    session = case[0]

    source = ConversationTurnSource(
        **source_values(case, **overrides),
    )

    session.add(source)
    session.flush()

    return source


def test_source_creation(source_case):
    source = make_source(source_case)

    assert source.turn_id == source_case[2]
    assert source.document_id == source_case[3]
    assert source.workspace_id == source_case[1]
    assert source.citation_id == "S1"
    assert source.page_number == 1
    assert source.created_at is not None


@pytest.mark.parametrize("citation_id", ["S1", "S10", "S20"])
def test_valid_citation_ids(source_case, citation_id):
    source = make_source(
        source_case,
        citation_id=citation_id,
    )

    assert source.citation_id == citation_id


def test_upper_boundaries(source_case):
    source = make_source(
        source_case,
        citation_id="S20",
        page_number=500,
        chunk_index=20000,
        start_char=199999,
        end_char=200000,
    )

    assert source.end_char == 200000


@pytest.mark.parametrize(
    "overrides",
    [
        {"citation_id": ""},
        {"citation_id": "S0"},
        {"citation_id": "S21"},
        {"citation_id": "S01"},
        {"citation_id": "SX"},
        {"citation_id": "s1"},
        {"page_number": 0},
        {"page_number": 501},
        {"chunk_index": 0},
        {"chunk_index": 20001},
        {"start_char": -1},
        {"end_char": 0},
        {"end_char": 200001},
        {"start_char": 100, "end_char": 100},
        {"start_char": 101, "end_char": 100},
        {"document_id": uuid4()},
        {"turn_id": uuid4()},
        {"workspace_id": uuid4()},
        {"document_id": None},
        {"turn_id": None},
    ],
)
def test_invalid_source_rejected(source_case, overrides):
    session = source_case[0]

    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(
            insert(ConversationTurnSource.__table__).values(
                **source_values(source_case, **overrides)
            )
        )


def test_duplicate_citation_rejected(source_case):
    session = source_case[0]

    make_source(source_case)

    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(
            insert(ConversationTurnSource).values(**source_values(source_case))
        )


def test_multiple_citations(source_case):
    first = make_source(source_case, citation_id="S1")
    second = make_source(source_case, citation_id="S2")

    assert first.turn_id == second.turn_id
    assert first.citation_id != second.citation_id


def test_multiple_source_documents(source_case):
    session, workspace_id, _, _ = source_case

    second_document = make_document(session, workspace_id)

    first = make_source(source_case)

    second = make_source(
        source_case,
        citation_id="S2",
        document_id=second_document.id,
    )

    assert first.document_id != second.document_id


def make_foreign_workspace(conversation_db):
    session, _, user_id = conversation_db

    workspace = Workspace(
        id=uuid4(),
        name=f"Foreign source test {uuid4().hex[:8]}",
    )

    session.add(workspace)
    session.flush()

    session.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=user_id,
            role="owner",
        )
    )

    session.flush()

    return workspace


def test_cross_workspace_document(
    source_case,
    conversation_db,
):
    session = source_case[0]
    workspace = make_foreign_workspace(conversation_db)

    foreign_document = make_document(
        session,
        workspace.id,
    )

    with pytest.raises(IntegrityError), session.begin_nested():
        make_source(
            source_case,
            document_id=foreign_document.id,
        )


def test_cross_workspace_turn(
    source_case,
    conversation_db,
):
    session, _, user_id = conversation_db
    workspace = make_foreign_workspace(conversation_db)

    conversation = make_conversation((session, workspace.id, user_id))

    foreign_turn = make_turn(
        (session, workspace.id, conversation.id),
        **terminal_values("answered"),
    )

    with pytest.raises(IntegrityError), session.begin_nested():
        make_source(
            source_case,
            turn_id=foreign_turn.id,
        )


def test_turn_deletion_cascades_sources(source_case):
    session, _, turn_id, _ = source_case

    make_source(source_case)

    session.execute(delete(ConversationTurn).where(ConversationTurn.id == turn_id))

    assert (
        session.scalar(
            select(ConversationTurnSource.turn_id).where(
                ConversationTurnSource.turn_id == turn_id
            )
        )
        is None
    )


def test_document_deletion_cascades_sources(source_case):
    session, _, turn_id, document_id = source_case

    make_source(source_case)

    session.execute(delete(Document).where(Document.id == document_id))

    assert (
        session.scalar(
            select(ConversationTurnSource.turn_id).where(
                ConversationTurnSource.turn_id == turn_id
            )
        )
        is None
    )


def test_conversation_deletion_cascades_sources(
    source_case,
    turn_case,
):
    session, _, turn_id, _ = source_case
    conversation_id = turn_case[2]

    make_source(source_case)

    session.execute(delete(Conversation).where(Conversation.id == conversation_id))

    assert (
        session.scalar(
            select(ConversationTurnSource.turn_id).where(
                ConversationTurnSource.turn_id == turn_id
            )
        )
        is None
    )
