import unicodedata
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.retrieval.settings import (
    MAX_DOCUMENT_FILTERS,
    MAX_QUERY_CHARACTERS,
    MAX_TOP_K,
)


def normalize_query(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("INVALID_QUERY")

    if len(value) > MAX_QUERY_CHARACTERS:
        raise ValueError("QUERY_TOO_LONG")

    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("INVALID_QUERY_ENCODING") from None

    if any(
        unicodedata.category(char) == "Cc" and char not in "\t\r\n" for char in value
    ):
        raise ValueError("INVALID_QUERY_CONTROL_CHARACTER")

    normalized = unicodedata.normalize("NFC", value)

    normalized = " ".join(normalized.split())

    if not normalized:
        raise ValueError("EMPTY_QUERY")

    if len(normalized) > MAX_QUERY_CHARACTERS:
        raise ValueError("QUERY_TOO_LONG")

    return normalized


class RetrievalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        strict=True,
        min_length=1,
        max_length=MAX_QUERY_CHARACTERS,
    )

    top_k: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=MAX_TOP_K,
    )

    document_ids: tuple[UUID, ...] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_DOCUMENT_FILTERS,
    )

    @field_validator("query", mode="before")
    @classmethod
    def validate_query(cls, value: str) -> str:
        return normalize_query(value)

    @field_validator("document_ids")
    @classmethod
    def validate_document_ids(
        cls,
        value: tuple[UUID, ...] | None,
    ) -> tuple[UUID, ...] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("DUPLICATE_DOCUMENT_IDS")

        return value
