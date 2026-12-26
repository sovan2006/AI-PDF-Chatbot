import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import DataError, IntegrityError
from test_ingestion_worker_integration import (
    worker_factory as worker_factory,
)

from app.db.models import (
    Conversation,
    User,
    Workspace,
    WorkspaceMember,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


@pytest.fixture
def conversation_db(worker_factory):
    with worker_factory() as session:
        try:
            user_id = uuid4()
            workspace_id = uuid4()

            session.add_all(
                [
                    User(
                        id=user_id,
                        auth_issuer="https://identity.example/",
                        auth_subject=f"conversation-test-{uuid4()}",
                    ),
                    Workspace(
                        id=workspace_id,
                        name=f"Conversation test {workspace_id}",
                    ),
                ]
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

            yield session, workspace_id, user_id

        finally:
            session.rollback()


def make_conversation(case, **overrides):
    session, workspace_id, user_id = case

    values = {
        "workspace_id": workspace_id,
        "owner_user_id": user_id,
    }

    values.update(overrides)

    conversation = Conversation(**values)

    session.add(conversation)
    session.flush()

    return conversation


def test_conversation_creation(conversation_db):
    _, workspace_id, user_id = conversation_db

    conversation = make_conversation(conversation_db)

    assert conversation.id is not None
    assert conversation.workspace_id == workspace_id
    assert conversation.owner_user_id == user_id

    assert conversation.title == "New conversation"
    assert conversation.created_at is not None
    assert conversation.updated_at >= conversation.created_at


@pytest.mark.parametrize(
    "title",
    [
        "Research discussion",
        "বাংলা নথি",
        "हिंदी दस्तावेज़",
        "A" * 150,
    ],
)
def test_valid_conversation_title(conversation_db, title):
    conversation = make_conversation(
        conversation_db,
        title=title,
    )

    assert conversation.title == title


@pytest.mark.parametrize(
    "title",
    [
        "",
        "   ",
        " Leading space",
        "Trailing space ",
        "Invalid\nTitle",
        "Invalid\tTitle",
        "A" * 151,
    ],
)
def test_invalid_conversation_title(conversation_db, title):
    error = DataError if len(title) > 150 else IntegrityError

    with pytest.raises(error):
        make_conversation(
            conversation_db,
            title=title,
        )


@pytest.mark.parametrize(
    "field",
    ["workspace_id", "owner_user_id"],
)
def test_missing_foreign_key(conversation_db, field):
    with pytest.raises(IntegrityError):
        make_conversation(
            conversation_db,
            **{field: uuid4()},
        )


def test_invalid_timestamps(conversation_db):
    now = datetime.now(UTC)

    with pytest.raises(IntegrityError):
        make_conversation(
            conversation_db,
            created_at=now,
            updated_at=now - timedelta(seconds=1),
        )


def test_unique_conversation_identifier(conversation_db):
    session, workspace_id, user_id = conversation_db

    conversation = make_conversation(conversation_db)

    with pytest.raises(IntegrityError):
        session.execute(
            insert(Conversation).values(
                id=conversation.id,
                workspace_id=workspace_id,
                owner_user_id=user_id,
                title="Duplicate conversation",
            )
        )


def test_user_deletion_cascades(conversation_db):
    session, _, user_id = conversation_db

    conversation = make_conversation(conversation_db)

    conversation_id = conversation.id

    session.execute(delete(User).where(User.id == user_id))

    result = session.scalar(
        select(Conversation.id).where(Conversation.id == conversation_id)
    )

    assert result is None


def test_workspace_deletion_cascades(conversation_db):
    session, workspace_id, _ = conversation_db

    conversation = make_conversation(conversation_db)

    conversation_id = conversation.id

    session.execute(delete(Workspace).where(Workspace.id == workspace_id))

    result = session.scalar(
        select(Conversation.id).where(Conversation.id == conversation_id)
    )

    assert result is None


def test_membership_removal_preserves_history(conversation_db):
    session, workspace_id, user_id = conversation_db

    conversation = make_conversation(conversation_db)

    conversation_id = conversation.id

    session.execute(
        delete(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )

    result = session.scalar(
        select(Conversation.id).where(Conversation.id == conversation_id)
    )

    assert result == conversation_id
