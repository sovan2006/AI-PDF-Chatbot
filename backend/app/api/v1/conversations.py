from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError

from app.api.v1.conversation_runtime import SharedConversationRuntime
from app.api.v1.retrieval_body import bounded_request
from app.schemas.conversation import (
    ConversationCreate,
    ConversationListQuery,
    ConversationListResponse,
    ConversationRename,
    ConversationSummary,
    ConversationTurnListQuery,
    ConversationTurnRequest,
)
from app.schemas.conversation_turn import (
    ConversationTurnListResponse,
    ConversationTurnResponse,
)
from app.security.dependencies import CurrentIdentity
from app.services.conversation_answer import ConversationAnswerService
from app.services.conversation_auth import AuthenticatedConversationService
from app.services.conversation_history import ConversationHistoryService
from app.services.conversation_history_listing import (
    ConversationHistoryListingService,
)

ERROR_MESSAGES = {
    400: "Invalid request body.",
    401: "Authentication required.",
    403: "Access denied.",
    404: "Resource not found.",
    408: "Request body timed out.",
    409: "Conversation conflict.",
    413: "Conversation request too large.",
    415: "Unsupported content encoding.",
    422: "Invalid conversation request.",
    503: "Conversation service unavailable.",
}


class ConversationRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def protected_handler(request: Request):
            try:
                if request.method in {"POST", "PATCH"}:
                    request = await bounded_request(request)

                response = await handler(request)

            except RequestValidationError:
                response = JSONResponse(
                    status_code=422,
                    content={
                        "detail": ERROR_MESSAGES[422],
                    },
                )

            except HTTPException as exc:
                headers = {
                    key: value
                    for key, value in (exc.headers or {}).items()
                    if key.lower()
                    in {
                        "www-authenticate",
                        "retry-after",
                    }
                }

                response = JSONResponse(
                    status_code=exc.status_code,
                    content={
                        "detail": ERROR_MESSAGES.get(
                            exc.status_code,
                            "Request failed.",
                        ),
                    },
                    headers=headers,
                )

            response.headers["Cache-Control"] = "no-store"

            return response

        return protected_handler


router = APIRouter(
    prefix="/workspaces/{workspace_id}/conversations",
    tags=["Conversations"],
    route_class=ConversationRoute,
    responses={
        code: {"description": message} for code, message in ERROR_MESSAGES.items()
    },
)


def conversation_service(request: Request):
    return AuthenticatedConversationService(
        request.app.state.session_factory,
    )


def validate_query_parameters(
    request: Request,
    allowed: set[str],
) -> None:
    keys = [key for key, _ in request.query_params.multi_items()]

    if len(keys) != len(set(keys)) or not set(keys) <= allowed:
        raise HTTPException(
            status_code=422,
            detail=ERROR_MESSAGES[422],
        )


@router.post(
    "",
    response_model=ConversationSummary,
    status_code=201,
)
def create_conversation(
    workspace_id: UUID,
    body: ConversationCreate,
    request: Request,
    identity: CurrentIdentity,
) -> ConversationSummary:
    return conversation_service(request).create(
        identity,
        workspace_id,
        body,
    )


@router.get(
    "",
    response_model=ConversationListResponse,
)
def list_conversations(
    workspace_id: UUID,
    request: Request,
    identity: CurrentIdentity,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[
        str | None,
        Query(min_length=1, max_length=512),
    ] = None,
) -> ConversationListResponse:
    validate_query_parameters(
        request,
        {"limit", "cursor"},
    )

    try:
        query = ConversationListQuery(
            limit=limit,
            cursor=cursor,
        )

    except ValidationError:
        raise HTTPException(
            status_code=422,
            detail=ERROR_MESSAGES[422],
        ) from None

    return conversation_service(request).list(
        identity,
        workspace_id,
        query,
    )


@router.get(
    "/{conversation_id}",
    response_model=ConversationSummary,
)
def get_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    request: Request,
    identity: CurrentIdentity,
) -> ConversationSummary:
    return conversation_service(request).get(
        identity,
        workspace_id,
        conversation_id,
    )


@router.patch(
    "/{conversation_id}",
    response_model=ConversationSummary,
)
def rename_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    body: ConversationRename,
    request: Request,
    identity: CurrentIdentity,
) -> ConversationSummary:
    return conversation_service(request).rename(
        identity,
        workspace_id,
        conversation_id,
        body,
    )


@router.delete(
    "/{conversation_id}",
    status_code=204,
    response_class=Response,
)
def delete_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    request: Request,
    identity: CurrentIdentity,
) -> Response:
    conversation_service(request).delete(
        identity,
        workspace_id,
        conversation_id,
    )

    return Response(status_code=204)


@router.get(
    "/{conversation_id}/turns",
    response_model=ConversationTurnListResponse,
)
def list_conversation_turns(
    workspace_id: UUID,
    conversation_id: UUID,
    request: Request,
    identity: CurrentIdentity,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before_sequence: Annotated[
        int | None,
        Query(ge=1, le=2**63 - 1),
    ] = None,
) -> ConversationTurnListResponse:
    validate_query_parameters(
        request,
        {"limit", "before_sequence"},
    )

    try:
        query = ConversationTurnListQuery(
            limit=limit,
            before_sequence=before_sequence,
        )

    except ValidationError:
        raise HTTPException(
            status_code=422,
            detail=ERROR_MESSAGES[422],
        ) from None

    service = ConversationHistoryListingService(
        request.app.state.session_factory,
    )

    return service.list(
        identity,
        workspace_id,
        conversation_id,
        query,
    )


@router.get(
    "/{conversation_id}/turns/{turn_id}",
    response_model=ConversationTurnResponse,
)
def get_conversation_turn(
    workspace_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    request: Request,
    identity: CurrentIdentity,
) -> ConversationTurnResponse:
    service = ConversationHistoryService(
        request.app.state.session_factory,
    )

    return service.get(
        identity,
        workspace_id,
        conversation_id,
        turn_id,
    )


@router.post(
    "/{conversation_id}/turns",
    response_model=ConversationTurnResponse,
    responses={
        202: {
            "description": "Existing turn is processing",
            "model": ConversationTurnResponse,
        },
    },
)
def submit_conversation_turn(
    workspace_id: UUID,
    conversation_id: UUID,
    body: ConversationTurnRequest,
    request: Request,
    response: Response,
    identity: CurrentIdentity,
) -> ConversationTurnResponse:
    history = ConversationHistoryService(
        request.app.state.session_factory,
    )

    existing = history.find_by_request(
        identity,
        workspace_id,
        conversation_id,
        body,
    )

    if existing is not None:
        if existing.status == "processing":
            response.status_code = 202
            response.headers["Retry-After"] = "1"
        return existing

    generation_runtime = request.app.state.generation_runtime

    if generation_runtime is None or not getattr(generation_runtime, "enabled", True):
        raise HTTPException(
            status_code=503,
            detail=ERROR_MESSAGES[503],
        )

    slots = request.app.state.generation_slots

    if not slots.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail=ERROR_MESSAGES[503],
            headers={"Retry-After": "1"},
        )

    try:
        runtime = SharedConversationRuntime(generation_runtime)

        service = ConversationAnswerService(
            request.app.state.session_factory,
            runtime,
        )

        result = service.submit(
            identity,
            workspace_id,
            conversation_id,
            body,
        )

    finally:
        slots.release()

    if result.status == "processing":
        response.status_code = 202
        response.headers["Retry-After"] = "1"

    return result
