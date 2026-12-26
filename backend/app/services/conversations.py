from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.orm import Session

from app.db.models import Conversation
from app.schemas.conversation import (
    ConversationCreate,
    ConversationListQuery,
    ConversationListResponse,
    ConversationRename,
    ConversationSummary,
)
from app.security.permissions import WorkspacePermission
from app.security.workspace_access import authorize_workspace
from app.services.conversation_cursor import (
    decode_conversation_cursor,
    encode_conversation_cursor,
)


def _authorize_conversation_access(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
) -> None:
    authorize_workspace(
        session=session,
        user_id=user_id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.READ_DOCUMENTS,
        lock_for_write=True,
    )


def require_owned_conversation(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    *,
    lock_for_write: bool = False,
) -> Conversation:
    _authorize_conversation_access(
        session,
        user_id,
        workspace_id,
    )

    statement = (
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.workspace_id == workspace_id,
            Conversation.owner_user_id == user_id,
        )
        .execution_options(populate_existing=True)
    )

    if lock_for_write:
        statement = statement.with_for_update()

    conversation = session.scalars(statement).one_or_none()

    if conversation is None:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        )

    return conversation


def create_conversation(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    request: ConversationCreate,
) -> ConversationSummary:
    _authorize_conversation_access(
        session,
        user_id,
        workspace_id,
    )

    conversation = Conversation(
        workspace_id=workspace_id,
        owner_user_id=user_id,
        title=request.title,
    )

    session.add(conversation)
    session.flush()
    session.refresh(conversation)

    return ConversationSummary.model_validate(conversation)


def get_conversation(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
) -> ConversationSummary:
    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
    )

    return ConversationSummary.model_validate(conversation)


def rename_conversation(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    request: ConversationRename,
) -> ConversationSummary:
    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    if conversation.title != request.title:
        session.execute(
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.workspace_id == workspace_id,
                Conversation.owner_user_id == user_id,
            )
            .values(
                title=request.title,
                updated_at=func.greatest(
                    Conversation.updated_at,
                    func.clock_timestamp(),
                ),
            )
        )

        session.refresh(conversation)

    return ConversationSummary.model_validate(conversation)


def delete_conversation(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
) -> None:
    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    session.delete(conversation)
    session.flush()


def list_conversations(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    query: ConversationListQuery,
) -> ConversationListResponse:
    _authorize_conversation_access(
        session,
        user_id,
        workspace_id,
    )

    statement = (
        select(Conversation)
        .where(
            Conversation.workspace_id == workspace_id,
            Conversation.owner_user_id == user_id,
        )
        .order_by(
            Conversation.updated_at.desc(),
            Conversation.id.desc(),
        )
        .limit(query.limit + 1)
        .execution_options(populate_existing=True)
    )

    if query.cursor is not None:
        updated_at, conversation_id = decode_conversation_cursor(
            query.cursor,
            workspace_id,
            user_id,
        )

        statement = statement.where(
            tuple_(
                Conversation.updated_at,
                Conversation.id,
            )
            < tuple_(updated_at, conversation_id)
        )

    rows = session.scalars(statement).all()

    has_more = len(rows) > query.limit
    page = rows[: query.limit]

    next_cursor = None

    if has_more:
        last = page[-1]

        next_cursor = encode_conversation_cursor(
            last.updated_at,
            last.id,
            workspace_id,
            user_id,
        )

    return ConversationListResponse(
        items=tuple(ConversationSummary.model_validate(row) for row in page),
        next_cursor=next_cursor,
    )
