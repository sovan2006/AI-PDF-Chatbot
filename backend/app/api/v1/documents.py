import asyncio
from typing import Annotated
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.db.dependencies import DatabaseSession
from app.documents.download import (
    DownloadIntegrityError,
    VerifiedPDFResponse,
    verify_document,
)
from app.documents.exceptions import (
    DocumentValidationError,
    UnsupportedMediaType,
    UploadTooLarge,
    ValidationUnavailable,
)
from app.documents.validation import prepare_pdf
from app.schemas.document import (
    DocumentListResponse,
    DocumentResponse,
    DocumentSort,
    DocumentStatus,
)
from app.schemas.document_processing import DocumentProcessingResponse
from app.security.current_user import CurrentUser
from app.services import document_deletion
from app.services.document_processing import get_document_processing
from app.services.documents import (
    authorize_upload,
    get_document_metadata,
    get_download_ticket,
    list_documents,
    store_document,
)
from app.storage.base import StorageError

router = APIRouter(
    prefix="/workspaces/{workspace_id}/documents",
    tags=["Documents"],
)


def get_upload_user(
    workspace_id: UUID,
    user: CurrentUser,
    session: DatabaseSession,
) -> UUID:
    return authorize_upload(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
    )


UploadUser = Annotated[UUID, Depends(get_upload_user)]


def get_content_length(request: Request) -> int | None:
    values = request.headers.getlist("content-length")

    if not values:
        return None

    if len(values) != 1:
        raise HTTPException(
            status_code=400,
            detail="Invalid Content-Length.",
        )

    value = values[0]

    if not value.isascii() or not value.isdigit() or len(value) > 20:
        raise HTTPException(
            status_code=400,
            detail="Invalid Content-Length.",
        )

    return int(value)


async def bounded_chunks(request: Request):
    async with asyncio.timeout(60):
        async for chunk in request.stream():
            yield chunk


@router.post(
    "",
    response_model=DocumentResponse,
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/pdf": {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                    },
                },
            },
        },
    },
)
async def upload_document(
    workspace_id: UUID,
    request: Request,
    response: Response,
    user_id: UploadUser,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> DocumentResponse:
    response.headers["Cache-Control"] = "no-store"

    if request.app.state.settings.environment not in {
        "development",
        "testing",
    }:
        raise HTTPException(
            status_code=503,
            detail="Document uploads are not enabled in this environment.",
        )

    storage = request.app.state.document_storage

    if storage is None:
        raise HTTPException(
            status_code=503,
            detail="Document storage is unavailable.",
        )

    encoding = request.headers.get("content-encoding", "identity")

    if encoding.lower() != "identity":
        raise HTTPException(
            status_code=415,
            detail="Compressed request bodies are not supported.",
        )

    declared_length = get_content_length(request)
    settings = request.app.state.storage_settings
    slots = request.app.state.upload_slots

    try:
        await asyncio.wait_for(slots.acquire(), timeout=1)

    except TimeoutError:
        raise HTTPException(
            status_code=429,
            detail="Too many simultaneous uploads.",
            headers={"Retry-After": "2"},
        ) from None

    try:
        async with prepare_pdf(
            bounded_chunks(request),
            filename=filename,
            content_type=request.headers.get("content-type"),
            declared_length=declared_length,
            max_size_bytes=settings.storage_max_bytes,
        ) as pdf:
            return await run_in_threadpool(
                store_document,
                request.app.state.session_factory,
                storage,
                user_id,
                workspace_id,
                pdf,
            )

    except UnsupportedMediaType:
        raise HTTPException(
            status_code=415,
            detail="Only PDF documents are supported.",
        ) from None

    except UploadTooLarge:
        raise HTTPException(
            status_code=413,
            detail="The document exceeds the upload size limit.",
        ) from None

    except DocumentValidationError:
        raise HTTPException(
            status_code=422,
            detail="The PDF or filename is invalid.",
        ) from None

    except ValidationUnavailable:
        raise HTTPException(
            status_code=503,
            detail="PDF validation is unavailable.",
        ) from None

    except TimeoutError:
        raise HTTPException(
            status_code=408,
            detail="Document upload timed out.",
        ) from None

    except ClientDisconnect:
        raise HTTPException(
            status_code=400,
            detail="Document upload was interrupted.",
        ) from None

    finally:
        slots.release()


@router.get(
    "",
    response_model=DocumentListResponse,
)
def read_documents(
    workspace_id: UUID,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    search: Annotated[str | None, Query(min_length=1, max_length=150)] = None,
    status: DocumentStatus | None = None,
    sort: DocumentSort = "newest",
) -> DocumentListResponse:
    response.headers["Cache-Control"] = "no-store"

    if search is not None:
        search = search.strip()

        if not search or any(ord(char) < 32 or ord(char) == 127 for char in search):
            raise HTTPException(
                status_code=422,
                detail="Invalid document search.",
            )

    documents = list_documents(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        limit=limit + 1,
        offset=offset,
        search=search,
        status=status,
        sort=sort,
    )

    return DocumentListResponse(
        items=[
            DocumentResponse.model_validate(document) for document in documents[:limit]
        ],
        limit=limit,
        offset=offset,
        has_more=len(documents) > limit,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentResponse,
)
def read_document(
    workspace_id: UUID,
    document_id: UUID,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
) -> DocumentResponse:
    response.headers["Cache-Control"] = "no-store"

    document = get_document_metadata(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        document_id=document_id,
    )

    return DocumentResponse.model_validate(document)


@router.get(
    "/{document_id}/download",
    response_class=StreamingResponse,
    response_model=None,
    responses={
        200: {
            "content": {
                "application/pdf": {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                    }
                }
            }
        }
    },
)
def download_document(
    workspace_id: UUID,
    document_id: UUID,
    request: Request,
    user: CurrentUser,
    session: DatabaseSession,
) -> StreamingResponse:
    ticket = get_download_ticket(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        document_id=document_id,
    )

    if request.app.state.settings.environment not in {
        "development",
        "testing",
    }:
        raise HTTPException(
            status_code=503,
            detail="Document downloads are not enabled.",
        )

    storage = request.app.state.document_storage

    if storage is None:
        raise HTTPException(
            status_code=503,
            detail="Document storage is unavailable.",
        )

    slots = request.app.state.download_slots

    if not slots.acquire(timeout=1):
        raise HTTPException(
            status_code=429,
            detail="Too many simultaneous downloads.",
            headers={"Retry-After": "2"},
        )

    stream = None
    handed_off = False

    try:
        stream = verify_document(
            storage,
            ticket,
            max_size_bytes=(request.app.state.storage_settings.storage_max_bytes),
        )

        response = VerifiedPDFResponse(
            stream,
            ticket,
            release=slots.release,
        )

        handed_off = True

        return response

    except (
        DownloadIntegrityError,
        StorageError,
        OSError,
        BotoCoreError,
        ClientError,
    ):
        raise HTTPException(
            status_code=503,
            detail="Document could not be securely retrieved.",
        ) from None

    finally:
        if not handed_off:
            try:
                if stream is not None:
                    stream.close()

            finally:
                slots.release()


@router.delete(
    "/{document_id}",
    status_code=204,
    response_class=Response,
    response_model=None,
)
def remove_document(
    workspace_id: UUID,
    document_id: UUID,
    request: Request,
    user: CurrentUser,
    session: DatabaseSession,
) -> Response:
    if request.app.state.settings.environment not in {
        "development",
        "testing",
    }:
        raise HTTPException(
            status_code=503,
            detail="Document deletion unavailable.",
        )

    storage = request.app.state.document_storage

    if storage is None:
        raise HTTPException(
            status_code=503,
            detail="Document storage unavailable.",
        )

    document_deletion.delete_document(
        session=session,
        storage=storage,
        user_id=user.id,
        workspace_id=workspace_id,
        document_id=document_id,
    )

    return Response(
        status_code=204,
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/{document_id}/processing",
    response_model=DocumentProcessingResponse,
)
def read_document_processing(
    workspace_id: UUID,
    document_id: UUID,
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
) -> DocumentProcessingResponse:
    response.headers["Cache-Control"] = "no-store"

    return get_document_processing(
        session=session,
        user_id=user.id,
        workspace_id=workspace_id,
        document_id=document_id,
    )
