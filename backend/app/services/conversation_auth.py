from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.schemas.conversation import (
    ConversationCreate,
    ConversationListQuery,
    ConversationListResponse,
    ConversationRename,
    ConversationSummary,
)
from app.security.jwt import AuthenticatedIdentity
from app.services import conversations
from app.services.users import find_user


@contextmanager
def conversation_transaction(
    factory: sessionmaker[Session],
    identity: AuthenticatedIdentity,
) -> Iterator[tuple[Session, UUID]]:
    if not isinstance(identity, AuthenticatedIdentity):
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        with factory.begin() as session:
            session.execute(text("SET LOCAL statement_timeout = '5s'"))

            session.execute(text("SET LOCAL lock_timeout = '2s'"))

            user = find_user(session, identity)

            if user is None:
                raise HTTPException(
                    status_code=404,
                    detail="User profile has not been provisioned.",
                )

            yield session, user.id

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Conversation service unavailable.",
        ) from None


class AuthenticatedConversationService:
    def __init__(
        self,
        factory: sessionmaker[Session],
    ) -> None:
        self._factory = factory

    def create(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        request: ConversationCreate,
    ) -> ConversationSummary:
        with conversation_transaction(self._factory, identity) as (session, user_id):
            return conversations.create_conversation(
                session,
                user_id,
                workspace_id,
                request,
            )

    def list(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        query: ConversationListQuery,
    ) -> ConversationListResponse:
        with conversation_transaction(self._factory, identity) as (session, user_id):
            return conversations.list_conversations(
                session,
                user_id,
                workspace_id,
                query,
            )

    def get(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
    ) -> ConversationSummary:
        with conversation_transaction(self._factory, identity) as (session, user_id):
            return conversations.get_conversation(
                session,
                user_id,
                workspace_id,
                conversation_id,
            )

    def rename(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        request: ConversationRename,
    ) -> ConversationSummary:
        with conversation_transaction(self._factory, identity) as (session, user_id):
            return conversations.rename_conversation(
                session,
                user_id,
                workspace_id,
                conversation_id,
                request,
            )

    def delete(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
    ) -> None:
        with conversation_transaction(self._factory, identity) as (session, user_id):
            conversations.delete_conversation(
                session,
                user_id,
                workspace_id,
                conversation_id,
            )
