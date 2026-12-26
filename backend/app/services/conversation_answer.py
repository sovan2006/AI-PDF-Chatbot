"""Orchestrate persistent, evidence-grounded conversation turns."""

import logging
from typing import Protocol
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session, sessionmaker

from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationOutput,
)
from app.retrieval.query import RetrievalUnavailableError
from app.schemas.conversation import ConversationTurnRequest
from app.schemas.conversation_turn import ConversationTurnResponse
from app.schemas.generation import (
    GenerationRequest,
    GenerationResponse,
)
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_completion import (
    ConversationCompletionService,
)
from app.services.conversation_heartbeat import (
    ConversationLeaseLost,
    create_conversation_heartbeat,
)
from app.services.conversation_history import (
    ConversationHistoryService,
)
from app.services.conversation_leases import (
    ConversationLeaseService,
)
from app.services.conversation_reservation import (
    ConversationReservationService,
)
from app.services.conversation_sources import (
    ConversationSourceUnavailable,
)

logger = logging.getLogger("documind")


class AuthorizedGenerationRuntime(Protocol):
    def answer_authorized(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        request: GenerationRequest,
    ) -> GenerationResponse: ...


def _failure_code(error: Exception) -> str:
    if isinstance(error, ConversationSourceUnavailable):
        return "SOURCE_UNAVAILABLE"

    if isinstance(error, TimeoutError):
        return "GENERATION_TIMEOUT"

    if isinstance(error, InvalidGenerationOutput):
        return "GENERATION_FAILED"

    if isinstance(error, GenerationUnavailableError):
        if str(error) in (
            "GENERATION_TIMEOUT",
            "GENERATION_REQUEST_TIMEOUT",
        ):
            return "GENERATION_TIMEOUT"

        return "GENERATION_UNAVAILABLE"

    if isinstance(
        error,
        (
            RetrievalUnavailableError,
            ConversationLeaseLost,
        ),
    ):
        return "GENERATION_UNAVAILABLE"

    if isinstance(error, HTTPException):
        if error.status_code == 503:
            return "GENERATION_UNAVAILABLE"

    return "GENERATION_FAILED"


class ConversationAnswerService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        runtime: AuthorizedGenerationRuntime,
    ):
        self._runtime = runtime

        self._reservations = ConversationReservationService(
            factory,
        )

        self._leases = ConversationLeaseService(factory)

        self._completion = ConversationCompletionService(
            factory,
        )

        self._history = ConversationHistoryService(factory)

    def _record_failure(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        turn_id: UUID,
        lease_token: UUID,
        error: Exception,
    ) -> None:
        code = _failure_code(error)

        # Never log the question, source text, token, or exception
        # message from a model or external runtime.
        logger.warning(
            "conversation_generation_failed error_code=%s error_type=%s",
            code,
            type(error).__name__,
        )

        try:
            self._leases.fail(
                identity,
                workspace_id,
                conversation_id,
                turn_id,
                lease_token,
                code,
            )

        except HTTPException as failure:
            # A stale worker must not overwrite a completed turn
            # or modify a turn whose lease has expired.
            if failure.status_code != 409:
                raise

    def submit(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        request: ConversationTurnRequest,
    ) -> ConversationTurnResponse:
        if not isinstance(request, ConversationTurnRequest):
            raise ValueError(
                "INVALID_CONVERSATION_TURN_REQUEST",
            )

        generation_request = request.to_generation_request()

        reservation = self._reservations.reserve(
            identity,
            workspace_id,
            conversation_id,
            request,
        )

        turn_id = reservation.turn_id
        lease_token = reservation.lease_token

        if lease_token is None:
            # Idempotent replay: do not invoke the LLM again.
            return self._history.get(
                identity,
                workspace_id,
                conversation_id,
                turn_id,
            )

        try:
            heartbeat = create_conversation_heartbeat(
                self._leases,
                identity,
                workspace_id,
                conversation_id,
                turn_id,
                lease_token,
            )

            # The reservation transaction has already committed.
            # No transaction stays open during model inference.
            with heartbeat:
                response = self._runtime.answer_authorized(
                    identity,
                    workspace_id,
                    generation_request,
                )

            # Refuse to persist output if the worker lost its lease.
            heartbeat.ensure_active()

            self._completion.complete(
                identity,
                workspace_id,
                conversation_id,
                turn_id,
                lease_token,
                response,
            )

        except Exception as error:
            self._record_failure(
                identity,
                workspace_id,
                conversation_id,
                turn_id,
                lease_token,
                error,
            )

        # Never return unchecked, in-memory model output.
        # Return only the authorized persisted representation.
        return self._history.get(
            identity,
            workspace_id,
            conversation_id,
            turn_id,
        )
