from typing import Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.retrieval.settings import MAX_QUERY_CHARACTERS
from app.schemas.conversation import (
    MAX_PAGE_SIZE,
    MAX_SEQUENCE_NUMBER,
)
from app.schemas.generation import (
    AnswerLanguage,
    GenerationResponse,
)
from app.schemas.retrieval import normalize_query

TurnStatus = Literal[
    "processing",
    "answered",
    "insufficient_evidence",
    "failed",
    "redacted",
]

TurnErrorCode = Literal[
    "GENERATION_FAILED",
    "GENERATION_UNAVAILABLE",
    "GENERATION_TIMEOUT",
    "TURN_LEASE_EXPIRED",
    "SOURCE_UNAVAILABLE",
    "SOURCE_DELETED",
]

FAILED_ERROR_CODES = frozenset(
    {
        "GENERATION_FAILED",
        "GENERATION_UNAVAILABLE",
        "GENERATION_TIMEOUT",
        "TURN_LEASE_EXPIRED",
        "SOURCE_UNAVAILABLE",
    }
)

REDACTED_ERROR_CODES = frozenset(
    {
        "SOURCE_UNAVAILABLE",
        "SOURCE_DELETED",
    }
)


class ConversationTurnResponse(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    id: UUID
    workspace_id: UUID
    conversation_id: UUID
    client_request_id: UUID

    sequence_number: int = Field(
        strict=True,
        ge=1,
        le=MAX_SEQUENCE_NUMBER,
    )

    question: str = Field(
        strict=True,
        min_length=1,
        max_length=MAX_QUERY_CHARACTERS,
    )

    answer_language: AnswerLanguage
    status: TurnStatus

    response: GenerationResponse | None = None
    error_code: TurnErrorCode | None = None

    created_at: AwareDatetime
    completed_at: AwareDatetime | None = None

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        if normalize_query(value) != value:
            raise ValueError("NON_CANONICAL_STORED_QUESTION")

        return value

    @model_validator(mode="after")
    def validate_state(self) -> Self:
        if self.completed_at is not None and self.completed_at < self.created_at:
            raise ValueError("INVALID_TURN_TIMESTAMPS")

        if self.status == "processing":
            if (
                self.response is not None
                or self.error_code is not None
                or self.completed_at is not None
            ):
                raise ValueError("INVALID_PROCESSING_STATE")

            return self

        if self.completed_at is None:
            raise ValueError("TURN_COMPLETION_REQUIRED")

        if self.status in {"answered", "insufficient_evidence"}:
            if (
                self.response is None
                or self.response.status != self.status
                or self.error_code is not None
            ):
                raise ValueError("INVALID_COMPLETED_STATE")

            return self

        if self.response is not None:
            raise ValueError("TERMINAL_RESPONSE_MUST_BE_EMPTY")

        if self.status == "failed":
            if self.error_code not in FAILED_ERROR_CODES:
                raise ValueError("INVALID_FAILED_ERROR_CODE")

        elif self.error_code not in REDACTED_ERROR_CODES:
            raise ValueError("INVALID_REDACTED_ERROR_CODE")

        return self


class ConversationTurnListResponse(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    items: tuple[ConversationTurnResponse, ...] = Field(
        max_length=MAX_PAGE_SIZE,
    )

    next_before_sequence: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=MAX_SEQUENCE_NUMBER,
    )

    @model_validator(mode="after")
    def validate_page(self) -> Self:
        if not self.items:
            if self.next_before_sequence is not None:
                raise ValueError("EMPTY_PAGE_HAS_CURSOR")

            return self

        first = self.items[0]

        if any(
            item.workspace_id != first.workspace_id
            or item.conversation_id != first.conversation_id
            for item in self.items
        ):
            raise ValueError("MIXED_CONVERSATION_PAGE")

        sequences = [item.sequence_number for item in self.items]

        if any(
            left <= right
            for left, right in zip(
                sequences,
                sequences[1:],
                strict=False,
            )
        ):
            raise ValueError("INVALID_TURN_PAGE_ORDER")

        if (
            self.next_before_sequence is not None
            and self.next_before_sequence != sequences[-1]
        ):
            raise ValueError("INVALID_TURN_PAGE_CURSOR")

        return self
