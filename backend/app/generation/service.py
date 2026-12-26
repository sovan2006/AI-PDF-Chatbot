from collections.abc import Callable
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.generation.budget import (
    DEFAULT_SAFETY_MARGIN_TOKENS,
    plan_generation_prompt,
)
from app.generation.engine import (
    GenerationEngine,
    GenerationUnavailableError,
    InvalidGenerationOutput,
    InvalidGenerationPrompt,
)
from app.generation.evidence_engine import EvidenceEngine
from app.generation.grounding import (
    ClaimVerifier,
    verify_extractive_claim,
    verify_grounded_draft,
)
from app.generation.prompt import build_generation_prompt
from app.generation.provider import ProviderRequest
from app.retrieval.citations import build_retrieval_response
from app.retrieval.hybrid import HybridRetriever
from app.schemas.generation import (
    GenerationRequest,
    GenerationResponse,
)
from app.schemas.retrieval import RetrievalRequest
from app.security.jwt import AuthenticatedIdentity
from app.security.permissions import WorkspacePermission
from app.security.workspace_access import check_workspace_access
from app.services.users import find_user


def reauthorize_workspace(
    factory: sessionmaker[Session],
    identity: AuthenticatedIdentity,
    workspace_id: UUID,
) -> None:
    try:
        with factory.begin() as session:
            session.execute(text("SET TRANSACTION READ ONLY"))

            session.execute(text("SET LOCAL statement_timeout = '5s'"))

            user = find_user(
                session,
                identity,
            )

            if user is None:
                raise HTTPException(
                    status_code=404,
                    detail="User profile has not been provisioned.",
                )

            check_workspace_access(
                session,
                user.id,
                workspace_id,
                WorkspacePermission.READ_DOCUMENTS,
            )

    except SQLAlchemyError:
        raise GenerationUnavailableError(
            "GENERATION_AUTHORIZATION_UNAVAILABLE"
        ) from None


def _abstention() -> GenerationResponse:
    return GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    )


class RAGService:
    def __init__(
        self,
        retriever: HybridRetriever,
        engine: GenerationEngine,
        *,
        context_window_tokens: int,
        count_input_tokens: Callable[[ProviderRequest], int],
        verifier: ClaimVerifier | None = None,
        evidence_engine: EvidenceEngine | None = None,
        safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS,
    ):
        self._retriever = retriever
        self._engine = engine
        self._evidence_engine = evidence_engine
        self._context_window_tokens = context_window_tokens
        self._count_input_tokens = count_input_tokens
        self._safety_margin_tokens = safety_margin_tokens

        self._verifier = verify_extractive_claim if verifier is None else verifier

        self._extractive_only = self._verifier is verify_extractive_claim

    def answer_authorized(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        request: GenerationRequest,
    ) -> GenerationResponse:
        if not self._engine.settings.enabled:
            raise GenerationUnavailableError("GENERATION_DISABLED")

        if not isinstance(
            identity,
            AuthenticatedIdentity,
        ):
            raise InvalidGenerationPrompt("INVALID_AUTHENTICATED_IDENTITY")

        if not isinstance(workspace_id, UUID):
            raise InvalidGenerationPrompt("INVALID_WORKSPACE_ID")

        if not isinstance(request, GenerationRequest):
            raise InvalidGenerationPrompt("INVALID_GENERATION_REQUEST")

        retrieval_request = RetrievalRequest(
            query=request.query,
            top_k=request.top_k,
            document_ids=request.document_ids,
        )

        result = self._retriever.search_authorized_with_context(
            identity,
            workspace_id,
            retrieval_request,
        )

        try:
            retrieval = build_retrieval_response(result)

        except (AttributeError, TypeError, ValueError):
            raise GenerationUnavailableError("GENERATION_RETRIEVAL_INVALID") from None

        if not retrieval.passages:
            return _abstention()

        if self._evidence_engine is not None:
            prepared = build_generation_prompt(
                request,
                retrieval,
                extractive_only=True,
            )

            def authorize() -> None:
                reauthorize_workspace(
                    self._retriever.factory,
                    identity,
                    workspace_id,
                )

            response = self._evidence_engine.generate(
                prepared,
                request,
                authorize=authorize,
            )

            authorize()

            return response

        # Authorize before provider-backed token counting.
        reauthorize_workspace(
            self._retriever.factory,
            identity,
            workspace_id,
        )

        budget = plan_generation_prompt(
            request,
            retrieval,
            self._engine.settings,
            context_window_tokens=(self._context_window_tokens),
            count_input_tokens=(self._count_input_tokens),
            safety_margin_tokens=(self._safety_margin_tokens),
            extractive_only=self._extractive_only,
        )

        # Recheck membership before exposing evidence to a model.
        reauthorize_workspace(
            self._retriever.factory,
            identity,
            workspace_id,
        )

        # No database transaction is held during inference.
        draft = self._engine.generate(budget.prepared.prompt)

        try:
            response = verify_grounded_draft(
                draft,
                budget.prepared,
                verifier=self._verifier,
            )

        except InvalidGenerationOutput as exc:
            if str(exc) != "GENERATION_CLAIM_NOT_SUPPORTED":
                raise

            response = _abstention()

        # Do not return answers if access has been revoked.
        reauthorize_workspace(
            self._retriever.factory,
            identity,
            workspace_id,
        )

        return response
