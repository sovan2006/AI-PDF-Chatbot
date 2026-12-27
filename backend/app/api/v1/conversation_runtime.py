from threading import BoundedSemaphore
from uuid import UUID

from app.generation.engine import GenerationUnavailableError
from app.schemas.generation import GenerationRequest, GenerationResponse
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_answer import AuthorizedGenerationRuntime


class SharedConversationRuntime:
    def __init__(
        self,
        runtime: AuthorizedGenerationRuntime | None,
        slots: BoundedSemaphore | None = None,
    ):
        self._runtime = runtime
        self._slots = slots

    def answer_authorized(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        request: GenerationRequest,
    ) -> GenerationResponse:
        if self._runtime is None:
            raise GenerationUnavailableError("GENERATION_DISABLED")

        if self._slots is None:
            return self._runtime.answer_authorized(
                identity,
                workspace_id,
                request,
            )

        if not self._slots.acquire(blocking=False):
            raise GenerationUnavailableError("GENERATION_CAPACITY_EXCEEDED")

        try:
            return self._runtime.answer_authorized(
                identity,
                workspace_id,
                request,
            )

        finally:
            self._slots.release()
