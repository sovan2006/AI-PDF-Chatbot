import asyncio
import json
import time
from contextlib import asynccontextmanager
from threading import BoundedSemaphore
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from starlette.concurrency import run_in_threadpool

from app.api.v1.auth import router as auth_router
from app.api.v1.conversations import router as conversation_router
from app.api.v1.documents import router as document_router
from app.api.v1.generation import router as generation_router
from app.api.v1.health import router as health_router
from app.api.v1.retrieval import router as retrieval_router
from app.api.v1.workspaces import router as workspace_router
from app.core.config import Settings
from app.core.logging import configure_logging
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.embeddings.settings import EmbeddingSettings
from app.generation.runtime import (
    GenerationRuntime,
    GenerationRuntimeSettings,
)
from app.generation.settings import GenerationSettings
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.query import QueryEmbedder
from app.retrieval.settings import RetrievalSettings
from app.security.jwt import JWTVerifier
from app.security.settings import AuthSettings
from app.storage.factory import build_storage
from app.storage.settings import StorageSettings


def create_app(
    settings: Settings | None = None,
    *,
    database_engine: Engine | None = None,
    auth_verifier: JWTVerifier | None = None,
    retrieval_settings: RetrievalSettings | None = None,
    generation_settings: GenerationSettings | None = None,
    generation_runtime_settings: GenerationRuntimeSettings | None = None,
) -> FastAPI:
    settings = settings or Settings()
    logger = configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        engine = (
            database_engine
            if database_engine is not None
            else build_engine(DatabaseSettings())
        )

        try:
            application.state.database_engine = engine
            application.state.session_factory = build_session_factory(engine)
            verifier = auth_verifier

            if verifier is None and (
                settings.auth_enabled
                or settings.environment in {"staging", "production"}
            ):
                verifier = JWTVerifier(AuthSettings())

            application.state.auth_verifier = verifier

            configured_retrieval = retrieval_settings

            if configured_retrieval is None:
                configured_retrieval = (
                    RetrievalSettings(
                        _env_file=None,
                        enabled=False,
                    )
                    if settings.environment == "testing"
                    else RetrievalSettings()
                )

            embedding_settings = (
                EmbeddingSettings(
                    _env_file=None,
                    enabled=False,
                )
                if settings.environment == "testing"
                else EmbeddingSettings()
            )

            application.state.retrieval_service = HybridRetriever(
                application.state.session_factory,
                configured_retrieval,
                embedder=QueryEmbedder(
                    settings=configured_retrieval,
                    embedding_settings=embedding_settings,
                ),
            )

            application.state.retrieval_slots = BoundedSemaphore(1)
            application.state.generation_slots = BoundedSemaphore(1)

            configured_generation = generation_settings

            if configured_generation is None:
                configured_generation = (
                    GenerationSettings(
                        _env_file=None,
                        enabled=False,
                    )
                    if settings.environment == "testing"
                    else GenerationSettings()
                )

            application.state.retrieval_settings = configured_retrieval
            application.state.embedding_settings = embedding_settings
            application.state.generation_settings = configured_generation
            application.state.generation_runtime_settings = None

            if (
                configured_generation.enabled
                and configured_retrieval.enabled
                and not embedding_settings.enabled
            ):
                logger.warning(
                    "generation_enabled_without_embeddings "
                    "retrieval_and_generation_require_embeddings=true"
                )

            application.state.generation_runtime = None

            if configured_generation.enabled and configured_retrieval.enabled:
                configured_runtime = generation_runtime_settings

                if configured_runtime is None:
                    configured_runtime = (
                        GenerationRuntimeSettings(_env_file=None)
                        if settings.environment == "testing"
                        else GenerationRuntimeSettings()
                    )

                application.state.generation_runtime_settings = configured_runtime
                application.state.generation_runtime = GenerationRuntime(
                    application.state.retrieval_service,
                    configured_generation,
                    configured_runtime,
                )

            storage_settings = (
                StorageSettings(_env_file=None)
                if settings.environment == "testing"
                else StorageSettings()
            )

            application.state.storage_settings = storage_settings
            application.state.upload_slots = asyncio.Semaphore(4)
            application.state.download_slots = BoundedSemaphore(4)
            application.state.document_storage = None

            if settings.environment == "development" or (
                settings.environment in {"staging", "production"}
                and (
                    storage_settings.storage_backend == "s3"
                    or storage_settings.storage_allow_local_in_production
                )
            ):
                application.state.document_storage = await run_in_threadpool(
                    build_storage,
                    storage_settings,
                )

            yield
        finally:
            engine.dispose()

    docs_enabled = settings.environment != "production"

    app = FastAPI(
        lifespan=lifespan,
        title=settings.app_name,
        version=settings.app_version,
        description="Intelligent Document Knowledge Assistant API",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],
        expose_headers=[
            "Content-Disposition",
            "X-Request-ID",
            "Retry-After",
        ],
    )

    @app.middleware("http")
    async def request_middleware(request: Request, call_next):
        request_id = str(uuid4())
        request.state.request_id = request_id
        started_at = time.perf_counter()

        try:
            response = await call_next(request)

        except Exception as exc:
            logger.error(
                "request_failed request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )

            response = JSONResponse(
                status_code=500,
                content={
                    "error": {
                        "code": "INTERNAL_SERVER_ERROR",
                        "message": "An unexpected error occurred.",
                        "request_id": request_id,
                    }
                },
            )

        duration_ms = round(
            (time.perf_counter() - started_at) * 1000,
            2,
        )

        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()"
        )

        route = request.scope.get("route")

        if request.url.path.startswith("/api/v1/"):
            response.headers.setdefault("Cache-Control", "no-store")

        logger.info(
            json.dumps(
                {
                    "request_id": request_id,
                    "method": request.method,
                    "route": getattr(route, "path", "unmatched"),
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                }
            )
        )

        return response

    @app.get("/", tags=["General"])
    def root():
        return {
            "message": "Welcome to DocuMind AI",
            "version": settings.app_version,
            "status": "online",
        }

    app.include_router(
        health_router,
        prefix="/api/v1",
    )

    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(workspace_router, prefix="/api/v1")
    app.include_router(document_router, prefix="/api/v1")
    app.include_router(retrieval_router, prefix="/api/v1")
    app.include_router(generation_router, prefix="/api/v1")
    app.include_router(conversation_router, prefix="/api/v1")

    return app


app = create_app()
