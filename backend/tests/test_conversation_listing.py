import os

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from test_conversation_schema import conversation_db as conversation_db
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_service import (
    create_default,
    make_other_user,
)
from test_conversation_turn_source_schema import make_foreign_workspace

from app.db.models import WorkspaceMember
from app.schemas.conversation import (
    ConversationCreate,
    ConversationListQuery,
    ConversationRename,
)
from app.services.conversations import (
    create_conversation,
    delete_conversation,
    list_conversations,
    rename_conversation,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


def list_owned(case, **kwargs):
    session, workspace_id, user_id = case

    return list_conversations(
        session,
        user_id,
        workspace_id,
        ConversationListQuery(**kwargs),
    )


def test_empty_conversation_list(conversation_db):
    page = list_owned(conversation_db)

    assert page.items == ()
    assert page.next_cursor is None


def test_single_conversation(conversation_db):
    created = create_default(conversation_db)

    page = list_owned(conversation_db)

    assert page.items == (created,)
    assert page.next_cursor is None


def test_keyset_pagination_with_ties(conversation_db):
    created = [create_default(conversation_db) for _ in range(5)]

    expected = sorted(
        created,
        key=lambda row: (
            row.updated_at,
            row.id.int,
        ),
        reverse=True,
    )

    first = list_owned(conversation_db, limit=2)

    second = list_owned(
        conversation_db,
        limit=2,
        cursor=first.next_cursor,
    )

    third = list_owned(
        conversation_db,
        limit=2,
        cursor=second.next_cursor,
    )

    assert len(first.items) == 2
    assert len(second.items) == 2
    assert len(third.items) == 1

    assert list(first.items + second.items + third.items) == expected

    assert third.next_cursor is None


def test_exact_page_size_has_no_cursor(conversation_db):
    create_default(conversation_db)
    create_default(conversation_db)

    page = list_owned(conversation_db, limit=2)

    assert len(page.items) == 2
    assert page.next_cursor is None


def test_owner_and_workspace_isolation(conversation_db):
    session, workspace_id, user_id = conversation_db

    owned = create_default(conversation_db)

    other_user = make_other_user(
        session,
        workspace_id,
    )

    create_conversation(
        session,
        other_user,
        workspace_id,
        ConversationCreate(),
    )

    foreign = make_foreign_workspace(conversation_db)

    create_conversation(
        session,
        user_id,
        foreign.id,
        ConversationCreate(),
    )

    assert list_owned(conversation_db).items == (owned,)


def test_non_member_cannot_list(conversation_db):
    session, workspace_id, _ = conversation_db

    other_user = make_other_user(session)

    with pytest.raises(HTTPException) as exc:
        list_owned(
            (session, workspace_id, other_user),
            cursor="bad",
        )

    assert exc.value.status_code == 404


def test_invalid_cursor_rejected(conversation_db):
    with pytest.raises(HTTPException) as exc:
        list_owned(
            conversation_db,
            cursor="bad",
        )

    assert exc.value.status_code == 400


def test_cursor_cannot_cross_workspace(conversation_db):
    session, _, user_id = conversation_db

    create_default(conversation_db)
    create_default(conversation_db)

    page = list_owned(conversation_db, limit=1)

    foreign = make_foreign_workspace(conversation_db)

    with pytest.raises(HTTPException) as exc:
        list_owned(
            (session, foreign.id, user_id),
            cursor=page.next_cursor,
        )

    assert exc.value.status_code == 400


def test_cursor_cannot_cross_user(conversation_db):
    session, workspace_id, _ = conversation_db

    create_default(conversation_db)
    create_default(conversation_db)

    page = list_owned(conversation_db, limit=1)

    other_user = make_other_user(session, workspace_id)

    with pytest.raises(HTTPException) as exc:
        list_owned(
            (session, workspace_id, other_user),
            cursor=page.next_cursor,
        )

    assert exc.value.status_code == 400


def test_deleted_cursor_anchor(conversation_db):
    session, workspace_id, user_id = conversation_db

    created = [create_default(conversation_db) for _ in range(3)]

    first = list_owned(conversation_db, limit=1)

    removed_id = first.items[0].id

    delete_conversation(
        session,
        user_id,
        workspace_id,
        removed_id,
    )

    remaining = list_owned(
        conversation_db,
        cursor=first.next_cursor,
    )

    assert {item.id for item in remaining.items} == {
        item.id for item in created if item.id != removed_id
    }

    assert remaining.next_cursor is None


def test_membership_revocation_between_pages(
    conversation_db,
):
    session, workspace_id, user_id = conversation_db

    create_default(conversation_db)
    create_default(conversation_db)

    first = list_owned(conversation_db, limit=1)

    session.execute(
        delete(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )

    with pytest.raises(HTTPException) as exc:
        list_owned(
            conversation_db,
            cursor=first.next_cursor,
        )

    assert exc.value.status_code == 404


def test_renamed_conversation_moves_to_top(
    conversation_db,
):
    session, workspace_id, user_id = conversation_db

    create_default(conversation_db)
    create_default(conversation_db)

    before = list_owned(conversation_db)

    target = before.items[-1]

    rename_conversation(
        session,
        user_id,
        workspace_id,
        target.id,
        ConversationRename(title="Updated research"),
    )

    after = list_owned(conversation_db)

    assert after.items[0].id == target.id
    assert after.items[0].title == "Updated research"
