from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Document
from app.documents.download import DownloadTicket
from app.documents.validation import PreparedPDF
from app.schemas.document import DocumentResponse, DocumentSort, DocumentStatus
from app.security.permissions import WorkspacePermission
from app.security.workspace_access import authorize_workspace
from app.services.ingestion_queue import enqueue_job, lock_document
from app.storage.base import (
    DocumentStorage,
    StorageError,
    document_storage_key,
)


def authorize_upload(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
) -> UUID:
    try:
        authorize_workspace(
            session=session,
            user_id=user_id,
            workspace_id=workspace_id,
            permission=WorkspacePermission.UPLOAD_DOCUMENTS,
        )

        return user_id

    finally:
        session.rollback()


def store_document(
    session_factory,
    storage: DocumentStorage,
    user_id: UUID,
    workspace_id: UUID,
    pdf: PreparedPDF,
) -> DocumentResponse:
    document_id = uuid4()

    storage_key = document_storage_key(
        workspace_id,
        document_id,
    )

    try:
        with session_factory.begin() as session:
            authorize_workspace(
                session=session,
                user_id=user_id,
                workspace_id=workspace_id,
                permission=WorkspacePermission.UPLOAD_DOCUMENTS,
                lock_for_write=True,
            )

            existing_id = session.scalar(
                select(Document.id).where(
                    Document.workspace_id == workspace_id,
                    Document.sha256 == pdf.sha256,
                )
            )

            if existing_id is not None:
                raise HTTPException(
                    status_code=409,
                    detail="This document already exists in the workspace.",
                )

            document = Document(
                id=document_id,
                workspace_id=workspace_id,
                uploaded_by=user_id,
                original_filename=pdf.filename,
                content_type=pdf.content_type,
                size_bytes=pdf.size_bytes,
                sha256=pdf.sha256,
                storage_key=storage_key,
                status="pending",
            )

            session.add(document)
            session.flush()

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Document metadata could not be reserved.",
        ) from None

    try:
        pdf.stream.seek(0)

        storage.put(
            storage_key,
            pdf.stream,
            size_bytes=pdf.size_bytes,
        )

    except StorageError:
        # Preserve the pending reservation for reconciliation.
        # Storage failures can have an uncertain remote outcome.
        raise HTTPException(
            status_code=503,
            detail="Document storage could not be confirmed.",
        ) from None

    try:
        with session_factory.begin() as session:
            document = lock_document(session, document_id)

            if document is None or document.status != "pending":
                raise HTTPException(
                    status_code=503,
                    detail="Document finalization failed.",
                )

            document.status = "stored"

            session.flush()
            enqueue_job(session, document.id)
            session.refresh(document)

            result = DocumentResponse.model_validate(document)

        return result

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Document finalization could not be confirmed.",
        ) from None


def list_documents(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    *,
    limit: int,
    offset: int,
    search: str | None = None,
    status: DocumentStatus | None = None,
    sort: DocumentSort = "newest",
) -> list[Document]:
    authorize_workspace(
        session=session,
        user_id=user_id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.READ_DOCUMENTS,
    )

    statement = select(Document).where(
        Document.workspace_id == workspace_id,
    )

    if search is not None:
        statement = statement.where(
            Document.original_filename.icontains(
                search,
                autoescape=True,
            )
        )

    if status is not None:
        statement = statement.where(Document.status == status)

    if sort == "oldest":
        statement = statement.order_by(
            Document.created_at.asc(),
            Document.id.asc(),
        )

    elif sort == "name_asc":
        statement = statement.order_by(
            func.lower(Document.original_filename).asc(),
            Document.id.asc(),
        )

    elif sort == "size_desc":
        statement = statement.order_by(
            Document.size_bytes.desc(),
            Document.id.desc(),
        )

    else:
        statement = statement.order_by(
            Document.created_at.desc(),
            Document.id.desc(),
        )

    statement = statement.offset(offset).limit(limit)

    return list(session.scalars(statement).all())


def get_document_metadata(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    document_id: UUID,
) -> Document:
    authorize_workspace(
        session=session,
        user_id=user_id,
        workspace_id=workspace_id,
        permission=WorkspacePermission.READ_DOCUMENTS,
    )

    document = session.scalar(
        select(Document).where(
            Document.workspace_id == workspace_id,
            Document.id == document_id,
        )
    )

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found.",
        )

    return document


def get_download_ticket(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    document_id: UUID,
) -> DownloadTicket:
    try:
        document = get_document_metadata(
            session=session,
            user_id=user_id,
            workspace_id=workspace_id,
            document_id=document_id,
        )

        if document.status != "stored":
            raise HTTPException(
                status_code=409,
                detail="Document is not available for download.",
            )

        expected_key = document_storage_key(
            workspace_id,
            document_id,
        )

        if document.storage_key != expected_key:
            raise HTTPException(
                status_code=503,
                detail="Document storage is unavailable.",
            )

        return DownloadTicket(
            storage_key=expected_key,
            filename=document.original_filename,
            size_bytes=document.size_bytes,
            sha256=document.sha256,
        )

    finally:
        session.rollback()
