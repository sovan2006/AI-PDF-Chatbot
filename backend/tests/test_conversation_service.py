import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select, update
from test_conversation_schema import conversation_db as conversation_db
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_turn_schema import turn_case as turn_case
from test_conversation_turn_source_schema import (
    make_foreign_workspace,
    make_source,
)
from test_conversation_turn_source_schema import source_case as source_case

from app.db.models import (
    Conversation,
    ConversationTurn,
    ConversationTurnSource,
    User,
    WorkspaceMember,
)
from app.schemas.conversation import (
    ConversationCreate,
    ConversationRename,
)
from app.services.conversations import (
    create_conversation,
    delete_conversation,
    get_conversation,
    rename_conversation,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


def create_default(case):
    session, workspace_id, user_id = case

    return create_conversation(
        session,
        user_id,
        workspace_id,
        ConversationCreate(),
    )


def make_other_user(session, workspace_id=None):
    user_id = uuid4()

    session.add(
        User(
            id=user_id,
            auth_issuer="https://identity.example/",
            auth_subject=f"conversation-test-{user_id}",
        )
    )

    session.flush()

    if workspace_id is not None:
        session.add(
            WorkspaceMember(
                workspace_id=workspace_id,
                user_id=user_id,
                role="admin",
            )
        )

        session.flush()

    return user_id


def test_create_conversation(conversation_db):
    session, workspace_id, user_id = conversation_db

    result = create_default(conversation_db)

    assert result.title == "New conversation"
    assert result.workspace_id == workspace_id

    row = session.get(Conversation, result.id)

    assert row.owner_user_id == user_id
    assert row.created_at <= row.updated_at


@pytest.mark.parametrize(
    "role",
    ["owner", "admin", "member", "viewer"],
)
def test_all_workspace_roles_can_create_own_conversation(
    conversation_db,
    role,
):
    session, workspace_id, user_id = conversation_db

    session.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
        .values(role=role)
    )

    result = create_default(conversation_db)

    assert result.workspace_id == workspace_id


def test_get_owned_conversation(conversation_db):
    session, workspace_id, user_id = conversation_db

    created = create_default(conversation_db)

    result = get_conversation(
        session,
        user_id,
        workspace_id,
        created.id,
    )

    assert result == created


def test_rename_conversation(conversation_db):
    session, workspace_id, user_id = conversation_db

    created = create_default(conversation_db)

    result = rename_conversation(
        session,
        user_id,
        workspace_id,
        created.id,
        ConversationRename(title="  Multilingual research  "),
    )

    assert result.title == "Multilingual research"
    assert result.updated_at >= created.updated_at


def test_rename_same_title_is_noop(conversation_db):
    session, workspace_id, user_id = conversation_db

    created = create_default(conversation_db)

    result = rename_conversation(
        session,
        user_id,
        workspace_id,
        created.id,
        ConversationRename(title=created.title),
    )

    assert result == created


def test_delete_conversation(conversation_db):
    session, workspace_id, user_id = conversation_db

    created = create_default(conversation_db)

    delete_conversation(
        session,
        user_id,
        workspace_id,
        created.id,
    )

    assert (
        session.scalar(select(Conversation.id).where(Conversation.id == created.id))
        is None
    )


def test_unknown_conversation(conversation_db):
    session, workspace_id, user_id = conversation_db

    with pytest.raises(HTTPException) as exc:
        get_conversation(
            session,
            user_id,
            workspace_id,
            uuid4(),
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Conversation not found."


@pytest.mark.parametrize(
    "operation",
    ["get", "rename", "delete"],
)
def test_other_workspace_member_cannot_access(
    conversation_db,
    operation,
):
    session, workspace_id, _ = conversation_db

    created = create_default(conversation_db)

    other_user_id = make_other_user(
        session,
        workspace_id,
    )

    with pytest.raises(HTTPException) as exc:
        if operation == "get":
            get_conversation(
                session,
                other_user_id,
                workspace_id,
                created.id,
            )

        elif operation == "rename":
            rename_conversation(
                session,
                other_user_id,
                workspace_id,
                created.id,
                ConversationRename(title="Unauthorized"),
            )

        else:
            delete_conversation(
                session,
                other_user_id,
                workspace_id,
                created.id,
            )

    assert exc.value.status_code == 404

    assert session.get(Conversation, created.id).title == created.title


def test_non_member_cannot_create(conversation_db):
    session, workspace_id, _ = conversation_db

    other_user_id = make_other_user(session)

    with pytest.raises(HTTPException) as exc:
        create_conversation(
            session,
            other_user_id,
            workspace_id,
            ConversationCreate(),
        )

    assert exc.value.status_code == 404


def test_cross_workspace_conversation_denied(
    conversation_db,
):
    session, workspace_id, user_id = conversation_db

    foreign = make_foreign_workspace(conversation_db)

    created = create_conversation(
        session,
        user_id,
        foreign.id,
        ConversationCreate(),
    )

    with pytest.raises(HTTPException) as exc:
        get_conversation(
            session,
            user_id,
            workspace_id,
            created.id,
        )

    assert exc.value.status_code == 404


def test_membership_revocation(conversation_db):
    session, workspace_id, user_id = conversation_db

    created = create_default(conversation_db)

    session.execute(
        delete(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )

    with pytest.raises(HTTPException) as exc:
        get_conversation(
            session,
            user_id,
            workspace_id,
            created.id,
        )

    assert exc.value.status_code == 404


def test_membership_rejoin_restores_own_access(
    conversation_db,
):
    session, workspace_id, user_id = conversation_db

    created = create_default(conversation_db)

    session.execute(
        delete(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )

    session.add(
        WorkspaceMember(
            workspace_id=workspace_id,
            user_id=user_id,
            role="viewer",
        )
    )

    session.flush()

    result = get_conversation(
        session,
        user_id,
        workspace_id,
        created.id,
    )

    assert result == created


def test_create_transaction_rollback(conversation_db):
    session = conversation_db[0]

    with session.begin_nested() as savepoint:
        created = create_default(conversation_db)
        savepoint.rollback()

    assert (
        session.scalar(select(Conversation.id).where(Conversation.id == created.id))
        is None
    )


def test_delete_cascades_turns_and_sources(
    conversation_db,
    turn_case,
    source_case,
):
    session, workspace_id, user_id = conversation_db
    conversation_id = turn_case[2]
    turn_id = source_case[2]

    make_source(source_case)

    delete_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
    )

    assert (
        session.scalar(
            select(ConversationTurn.id).where(ConversationTurn.id == turn_id)
        )
        is None
    )

    assert (
        session.scalar(
            select(ConversationTurnSource.turn_id).where(
                ConversationTurnSource.turn_id == turn_id
            )
        )
        is None
    )
