from dataclasses import replace
from threading import BoundedSemaphore
from time import monotonic
from typing import Protocol
from uuid import UUID

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)

from app.core.config import BACKEND_DIR
from app.generation.engine import (
    GenerationEngine,
    GenerationUnavailableError,
)
from app.generation.evidence_engine import EvidenceEngine
from app.generation.llama_cpp import LlamaCppProvider
from app.generation.provider import ProviderRequest
from app.generation.service import RAGService
from app.generation.settings import GenerationSettings
from app.retrieval.hybrid import HybridRetriever
from app.schemas.generation import (
    GenerationRequest,
    GenerationResponse,
)
from app.security.jwt import AuthenticatedIdentity


class GenerationRuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DOCUMIND_GENERATION_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llama_port: int = Field(
        default=8089,
        ge=1024,
        le=65535,
    )

    context_window_tokens: int = Field(
        default=4096,
        ge=256,
        le=32768,
    )

    safety_margin_tokens: int = Field(
        default=128,
        ge=32,
        le=1024,
    )

    request_timeout_seconds: float = Field(
        default=120,
        ge=1,
        le=180,
        allow_inf_nan=False,
    )


class RuntimeProvider(Protocol):
    def count_input_tokens(
        self,
        request: ProviderRequest,
    ) -> int: ...

    def generate(
        self,
        request: ProviderRequest,
    ) -> str: ...


class _DeadlineProvider:
    def __init__(
        self,
        provider: RuntimeProvider,
        deadline: float,
    ):
        self._provider = provider
        self._deadline = deadline

    def remaining(self) -> float:
        remaining = self._deadline - monotonic()

        if remaining <= 0:
            raise TimeoutError("GENERATION_REQUEST_TIMEOUT")

        return remaining

    def _bounded_request(
        self,
        request: ProviderRequest,
    ) -> ProviderRequest:
        return replace(
            request,
            timeout_seconds=min(
                request.timeout_seconds,
                self.remaining(),
            ),
        )

    def count_input_tokens(
        self,
        request: ProviderRequest,
    ) -> int:
        result = self._provider.count_input_tokens(self._bounded_request(request))

        self.remaining()

        return result

    def generate(
        self,
        request: ProviderRequest,
    ) -> str:
        result = self._provider.generate(self._bounded_request(request))

        self.remaining()

        return result


class GenerationRuntime:
    def __init__(
        self,
        retriever: HybridRetriever,
        settings: GenerationSettings,
        runtime_settings: GenerationRuntimeSettings,
        *,
        provider: RuntimeProvider | None = None,
    ):
        if settings.enabled and (
            settings.max_output_tokens + runtime_settings.safety_margin_tokens
            >= runtime_settings.context_window_tokens
        ):
            raise ValueError("GENERATION_CONTEXT_BUDGET_INVALID")

        self._retriever = retriever
        self._settings = settings
        self._runtime_settings = runtime_settings

        self._provider = (
            provider
            if provider is not None
            else LlamaCppProvider(
                port=runtime_settings.llama_port,
                context_window_tokens=(runtime_settings.context_window_tokens),
            )
        )

        self._capacity = BoundedSemaphore(1)

    @property
    def enabled(self) -> bool:
        return self._settings.enabled

    def answer_authorized(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        request: GenerationRequest,
    ) -> GenerationResponse:
        if not self._settings.enabled:
            raise GenerationUnavailableError("GENERATION_DISABLED")

        if not self._capacity.acquire(blocking=False):
            raise GenerationUnavailableError("GENERATION_CAPACITY_EXCEEDED")

        try:
            deadline = monotonic() + self._runtime_settings.request_timeout_seconds

            provider = _DeadlineProvider(
                self._provider,
                deadline,
            )

            engine = GenerationEngine(
                provider,
                self._settings,
            )

            evidence_engine = EvidenceEngine(
                provider,
                self._settings,
                context_window_tokens=(self._runtime_settings.context_window_tokens),
                count_input_tokens=provider.count_input_tokens,
                safety_margin_tokens=(self._runtime_settings.safety_margin_tokens),
                multi_evidence=self._settings.multi_evidence,
            )

            service = RAGService(
                self._retriever,
                engine,
                evidence_engine=evidence_engine,
                context_window_tokens=(self._runtime_settings.context_window_tokens),
                count_input_tokens=(provider.count_input_tokens),
                safety_margin_tokens=(self._runtime_settings.safety_margin_tokens),
            )

            result = service.answer_authorized(
                identity,
                workspace_id,
                request,
            )

            provider.remaining()

            return result

        except TimeoutError:
            raise GenerationUnavailableError("GENERATION_REQUEST_TIMEOUT") from None

        finally:
            self._capacity.release()
