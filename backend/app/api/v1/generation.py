from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError

from app.api.v1.retrieval_body import bounded_request
from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationPrompt,
)
from app.retrieval.query import (
    InvalidRetrievalQuery,
    RetrievalUnavailableError,
)
from app.schemas.generation import (
    GenerationRequest,
    GenerationResponse,
)
from app.security.dependencies import CurrentIdentity


class GenerationRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def protected_handler(request: Request):
            try:
                request = await bounded_request(request)
                response = await handler(request)

            except RequestValidationError:
                response = JSONResponse(
                    status_code=422,
                    content={"detail": "Invalid generation request."},
                )

            except HTTPException as exc:
                messages = {
                    400: "Invalid request body.",
                    408: "Request body timed out.",
                    413: "Generation request too large.",
                    401: "Authentication required.",
                    403: "Access denied.",
                    404: "Resource not found.",
                    422: "Invalid generation request.",
                    503: "Generation unavailable.",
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
    tags=["Generation"],
    route_class=GenerationRoute,
)


@router.post(
    "/{workspace_id}/generation/answer",
    response_model=GenerationResponse,
    responses={
        400: {"description": "Invalid request body"},
        408: {"description": "Request body timed out"},
        413: {"description": "Generation request too large"},
        401: {"description": "Authentication required"},
        403: {"description": "Access denied"},
        404: {"description": "Resource not found"},
        422: {"description": "Invalid generation request"},
        503: {"description": "Generation unavailable"},
    },
)
def generate_answer(
    workspace_id: UUID,
    body: GenerationRequest,
    request: Request,
    identity: CurrentIdentity,
) -> GenerationResponse:
    service = request.app.state.generation_runtime

    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Generation unavailable.",
        )

    slots = request.app.state.generation_slots

    if not slots.acquire(blocking=False):
        raise HTTPException(
            status_code=503,
            detail="Generation capacity exceeded.",
            headers={"Retry-After": "1"},
        )

    try:
        return service.answer_authorized(
            identity,
            workspace_id,
            body,
        )

    except (
        InvalidGenerationPrompt,
        InvalidRetrievalQuery,
    ):
        raise HTTPException(
            status_code=422,
            detail="Invalid generation request.",
        ) from None

    except GenerationUnavailableError as exc:
        headers = (
            {"Retry-After": "1"} if str(exc) == "GENERATION_CAPACITY_EXCEEDED" else None
        )

        raise HTTPException(
            status_code=503,
            detail="Generation unavailable.",
            headers=headers,
        ) from None

    except (
        RetrievalUnavailableError,
        ValidationError,
    ):
        raise HTTPException(
            status_code=503,
            detail="Generation unavailable.",
        ) from None

    finally:
        slots.release()
