from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Document
from app.security.permissions import WorkspacePermission
from app.security.workspace_access import authorize_workspace
from app.storage.base import (
    DocumentStorage,
    StorageError,
    document_storage_key,
)


def select_document(
    session: Session,
    workspace_id: UUID,
    document_id: UUID,
) -> Document | None:
    statement = (
        select(Document)
        .where(
            Document.workspace_id == workspace_id,
            Document.id == document_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    return session.scalars(statement).one_or_none()


def reserve_deletion(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    document_id: UUID,
) -> str:
    authorize_workspace(
        session=session,
        user_id=user_id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.DELETE_DOCUMENTS,
        lock_for_write=True,
    )

    document = select_document(
        session,
        workspace_id,
        document_id,
    )

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found.",
        )

    if document.status not in {
        "stored",
        "failed",
        "deleting",
    }:
        raise HTTPException(
            status_code=409,
            detail="Document cannot be deleted in its current state.",
        )

    expected_key = document_storage_key(
        workspace_id,
        document_id,
    )

    if document.storage_key != expected_key:
        raise HTTPException(
            status_code=503,
            detail="Document deletion unavailable.",
        )

    document.status = "deleting"

    session.commit()

    return expected_key


def finalize_deletion(
    session: Session,
    workspace_id: UUID,
    document_id: UUID,
    storage_key: str,
) -> None:
    document = select_document(
        session,
        workspace_id,
        document_id,
    )

    if document is None:
        session.commit()
        return

    if document.status != "deleting" or document.storage_key != storage_key:
        raise HTTPException(
            status_code=503,
            detail="Document deletion unavailable.",
        )

    session.delete(document)
    session.commit()


def delete_document(
    session: Session,
    storage: DocumentStorage,
    user_id: UUID,
    workspace_id: UUID,
    document_id: UUID,
) -> None:
    try:
        storage_key = reserve_deletion(
            session,
            user_id,
            workspace_id,
            document_id,
        )
    except HTTPException:
        session.rollback()
        raise
    except SQLAlchemyError:
        session.rollback()
        raise HTTPException(
            status_code=503,
            detail="Document deletion unavailable.",
        ) from None

    # No database transaction is held open during storage I/O.
    try:
        storage.delete(storage_key)
    except (
        StorageError,
        OSError,
        BotoCoreError,
        ClientError,
    ):
        raise HTTPException(
            status_code=503,
            detail="Document deletion incomplete. Retry later.",
        ) from None

    try:
        finalize_deletion(
            session,
            workspace_id,
            document_id,
            storage_key,
        )
    except HTTPException:
        session.rollback()
        raise
    except SQLAlchemyError:
        session.rollback()
        raise HTTPException(
            status_code=503,
            detail="Document deletion incomplete. Retry later.",
        ) from None
