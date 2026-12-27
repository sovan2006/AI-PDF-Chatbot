import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status

from app.db.health import database_is_ready
from app.embeddings.profile import EMBEDDING_PROFILE
from app.schemas.health import (
    ComponentState,
    HealthResponse,
    ReadinessDetailsResponse,
    ReadinessResponse,
)

router = APIRouter(tags=["Health"])


def _probe_llama_health(port: int) -> ComponentState:
    try:
        response = httpx.get(
            f"http://127.0.0.1:{port}/health",
            timeout=0.5,
            trust_env=False,
            follow_redirects=False,
        )
        return "ready" if response.status_code == 200 else "unavailable"
    except httpx.HTTPError:
        return "unavailable"


def _embedding_cache_ready(cache_dir, model_id: str, revision: str) -> bool:
    repo_dir = "models--" + model_id.replace("/", "--")
    snapshot = cache_dir / repo_dir / "snapshots" / revision
    return (snapshot / "config.json").is_file() and (
        snapshot / "model.safetensors"
    ).is_file()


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


@router.get(
    "/ready/details",
    response_model=ReadinessDetailsResponse,
    responses={503: {"model": ReadinessDetailsResponse}},
)
def readiness_details(
    request: Request,
    response: Response,
) -> ReadinessDetailsResponse:
    settings = request.app.state.settings

    if settings.environment == "production":
        raise HTTPException(
            status_code=404,
            detail="Not found.",
        )

    response.headers["Cache-Control"] = "no-store"

    database_ready = database_is_ready(request.app.state.database_engine)

    if not database_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    auth_state: ComponentState = (
        "ready"
        if getattr(request.app.state, "auth_verifier", None) is not None
        else ("disabled" if not settings.auth_enabled else "unavailable")
    )

    storage_state: ComponentState = (
        "ready"
        if getattr(request.app.state, "document_storage", None) is not None
        else (
            "disabled"
            if settings.environment not in {"development", "testing"}
            else "unavailable"
        )
    )

    embedding_settings = getattr(request.app.state, "embedding_settings", None)
    if embedding_settings is None or not embedding_settings.enabled:
        embedding_state: ComponentState = "disabled"
    else:
        embedding_state = (
            "ready"
            if _embedding_cache_ready(
                embedding_settings.cache_dir,
                EMBEDDING_PROFILE.model_id,
                EMBEDDING_PROFILE.model_revision,
            )
            else "unavailable"
        )

    retrieval_settings = getattr(request.app.state, "retrieval_settings", None)
    if retrieval_settings is None or not retrieval_settings.enabled:
        retrieval_state: ComponentState = "disabled"
    else:
        retrieval_state = (
            "ready" if database_ready and embedding_state == "ready" else "unavailable"
        )

    generation_settings = getattr(request.app.state, "generation_settings", None)
    generation_runtime = getattr(request.app.state, "generation_runtime", None)
    runtime_settings = getattr(request.app.state, "generation_runtime_settings", None)
    if generation_settings is None or not generation_settings.enabled:
        generation_state: ComponentState = "disabled"
    elif generation_runtime is None or runtime_settings is None:
        generation_state = "unavailable"
    else:
        generation_state = _probe_llama_health(runtime_settings.llama_port)

    return ReadinessDetailsResponse(
        status="ready" if database_ready else "not_ready",
        application_ready=database_ready,
        components={
            "database": "ready" if database_ready else "unavailable",
            "authentication": auth_state,
            "storage": storage_state,
            "embeddings": embedding_state,
            "retrieval": retrieval_state,
            "generation": generation_state,
        },
    )
