from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SourceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    citation_id: str = Field(pattern=r"^S(?:[1-9]|1[0-9]|20)$")
    document_id: UUID
    original_filename: str = Field(min_length=1, max_length=255)

    page_number: int = Field(strict=True, ge=1, le=500)
    chunk_index: int = Field(strict=True, ge=1, le=20000)

    start_char: int = Field(strict=True, ge=0, lt=200000)
    end_char: int = Field(strict=True, ge=1, le=200000)

    offset_basis: Literal["normalized_page_text"] = "normalized_page_text"

    text_source: Literal["native", "ocr"]
    normalization_status: Literal["usable", "review"]

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if self.end_char <= self.start_char:
            raise ValueError("INVALID_CITATION_OFFSETS")
        return self


class RetrievedPassage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    citation: SourceCitation
    text: str = Field(min_length=1, max_length=4000)

    token_count: int = Field(strict=True, ge=1, le=8192)

    rrf_score: float = Field(
        gt=0,
        allow_inf_nan=False,
    )

    dense_rank: int | None = Field(default=None, strict=True, ge=1, le=200)
    sparse_rank: int | None = Field(default=None, strict=True, ge=1, le=200)

    @model_validator(mode="after")
    def validate_passage(self) -> Self:
        expected_length = self.citation.end_char - self.citation.start_char

        if len(self.text) != expected_length:
            raise ValueError("INVALID_CITATION_TEXT_LENGTH")

        if not self.text.strip():
            raise ValueError("EMPTY_CITATION_TEXT")

        if self.dense_rank is None and self.sparse_rank is None:
            raise ValueError("MISSING_RETRIEVAL_RANK")

        return self


class RetrievalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_id: str = Field(pattern=r"^[0-9a-f]{64}$")

    dense_candidate_count: int = Field(strict=True, ge=0, le=200)
    sparse_candidate_count: int = Field(strict=True, ge=0, le=200)

    passages: tuple[RetrievedPassage, ...] = Field(max_length=20)

    total_tokens: int = Field(strict=True, ge=0, le=8192)
    token_budget: int = Field(strict=True, ge=1, le=8192)

    @model_validator(mode="after")
    def validate_response(self) -> Self:
        if sum(p.token_count for p in self.passages) != self.total_tokens:
            raise ValueError("INVALID_CONTEXT_TOKEN_TOTAL")

        if self.total_tokens > self.token_budget:
            raise ValueError("CONTEXT_BUDGET_EXCEEDED")

        ranges: dict[tuple[UUID, int], list[tuple[int, int]]] = {}

        for index, passage in enumerate(self.passages, start=1):
            citation = passage.citation

            if citation.citation_id != f"S{index}":
                raise ValueError("INVALID_CITATION_SEQUENCE")

            if (
                passage.dense_rank is not None
                and passage.dense_rank > self.dense_candidate_count
            ):
                raise ValueError("INVALID_DENSE_RANK")

            if (
                passage.sparse_rank is not None
                and passage.sparse_rank > self.sparse_candidate_count
            ):
                raise ValueError("INVALID_SPARSE_RANK")

            key = (citation.document_id, citation.page_number)

            intervals = ranges.setdefault(key, [])

            for start, end in intervals:
                if citation.start_char < end and start < citation.end_char:
                    raise ValueError("OVERLAPPING_CITATIONS")

            intervals.append((citation.start_char, citation.end_char))

        return self
