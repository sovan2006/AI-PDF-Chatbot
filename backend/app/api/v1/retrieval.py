from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError

from app.api.v1.retrieval_body import bounded_request
from app.retrieval.citations import build_retrieval_response
from app.retrieval.query import (
    InvalidRetrievalQuery,
    RetrievalUnavailableError,
)
from app.schemas.retrieval import RetrievalRequest
from app.schemas.retrieval_response import RetrievalResponse
from app.security.dependencies import CurrentIdentity


class RetrievalRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def protected_handler(request: Request):
            try:
                request = await bounded_request(request)
                response = await handler(request)

            except RequestValidationError:
                response = JSONResponse(
                    status_code=422,
                    content={"detail": "Invalid retrieval request."},
                )

            except HTTPException as exc:
                messages = {
                    400: "Invalid request body.",
                    408: "Request body timed out.",
                    413: "Retrieval request too large.",
                    401: "Authentication required.",
                    403: "Access denied.",
                    404: "Resource not found.",
                    422: "Invalid retrieval request.",
                    503: "Retrieval unavailable.",
                }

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
                        "detail": messages.get(
                            exc.status_code,
                            "Request failed.",
                        )
                    },
                    headers=headers,
                )

            response.headers["Cache-Control"] = "no-store"

            return response

        return protected_handler


router = APIRouter(
    prefix="/workspaces",
    tags=["Retrieval"],
    route_class=RetrievalRoute,
)


@router.post(
    "/{workspace_id}/retrieval/search",
    response_model=RetrievalResponse,
    responses={
        400: {"description": "Invalid request body"},
        408: {"description": "Request body timed out"},
        413: {"description": "Retrieval request too large"},
        401: {"description": "Authentication required"},
        403: {"description": "Access denied"},
        404: {"description": "Resource not found"},
        422: {"description": "Invalid retrieval request"},
        503: {"description": "Retrieval unavailable"},
    },
)
def retrieve_documents(
    workspace_id: UUID,
    body: RetrievalRequest,
    request: Request,
    identity: CurrentIdentity,
) -> RetrievalResponse:
    service = request.app.state.retrieval_service
    slots = request.app.state.retrieval_slots

    if not slots.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Retrieval capacity exceeded.",
            headers={"Retry-After": "1"},
        )

    try:
        result = service.search_authorized_with_context(
            identity,
            workspace_id,
            body,
        )

        return build_retrieval_response(result)

    except InvalidRetrievalQuery:
        raise HTTPException(
            status_code=422,
            detail="Invalid retrieval request.",
        ) from None

    except (RetrievalUnavailableError, ValidationError):
        raise HTTPException(
            status_code=503,
            detail="Retrieval unavailable.",
        ) from None

    finally:
        slots.release()
