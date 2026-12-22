from fastapi import APIRouter, Request, Response, status

from app.db.health import database_is_ready
from app.schemas.health import HealthResponse, ReadinessResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    settings = request.app.state.settings

    return HealthResponse(
        service=settings.app_name,
        version=settings.app_version,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
)
def readiness(
    request: Request,
    response: Response,
) -> ReadinessResponse:
    engine = request.app.state.database_engine
    database_ready = database_is_ready(engine)

    if not database_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if database_ready else "not_ready",
        checks={
            "application": True,
            "database": database_ready,
        },
    )
