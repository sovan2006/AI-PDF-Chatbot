import unicodedata
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    UUID4,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from app.schemas.generation import GenerationRequest

MAX_CONVERSATION_TITLE = 150
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20
MAX_CURSOR_LENGTH = 512
MAX_SEQUENCE_NUMBER = 2**63 - 1


def normalize_title(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("INVALID_CONVERSATION_TITLE")

    if len(value) > MAX_CONVERSATION_TITLE:
        raise ValueError("CONVERSATION_TITLE_TOO_LONG")

    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("INVALID_TITLE_ENCODING") from None

    if any(unicodedata.category(char) in {"Cc", "Zl", "Zp"} for char in value):
        raise ValueError("INVALID_TITLE_CHARACTER")

    normalized = unicodedata.normalize("NFC", value).strip()

    if not normalized:
        raise ValueError("EMPTY_CONVERSATION_TITLE")

    if len(normalized) > MAX_CONVERSATION_TITLE:
        raise ValueError("CONVERSATION_TITLE_TOO_LONG")

    return normalized


ConversationTitle = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=MAX_CONVERSATION_TITLE,
    ),
    BeforeValidator(normalize_title),
]

ConversationCursor = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=MAX_CURSOR_LENGTH,
        pattern=r"^[A-Za-z0-9_-]+$",
    ),
]


class ConversationCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    title: ConversationTitle = "New conversation"


class ConversationRename(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    title: ConversationTitle


class ConversationTurnRequest(GenerationRequest):
    client_request_id: UUID4

    def to_generation_request(self) -> GenerationRequest:
        return GenerationRequest(
            query=self.query,
            top_k=self.top_k,
            document_ids=self.document_ids,
            answer_language=self.answer_language,
        )


class ConversationPageQuery(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    limit: int = Field(
        default=DEFAULT_PAGE_SIZE,
        strict=True,
        ge=1,
        le=MAX_PAGE_SIZE,
    )


class ConversationListQuery(ConversationPageQuery):
    cursor: ConversationCursor | None = None


class ConversationTurnListQuery(ConversationPageQuery):
    before_sequence: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=MAX_SEQUENCE_NUMBER,
    )


class ConversationSummary(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        from_attributes=True,
    )

    id: UUID
    workspace_id: UUID
    title: ConversationTitle
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_timestamps(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("INVALID_CONVERSATION_TIMESTAMPS")

        return self


class ConversationListResponse(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    items: tuple[ConversationSummary, ...] = Field(
        max_length=MAX_PAGE_SIZE,
    )

    next_cursor: ConversationCursor | None = None
