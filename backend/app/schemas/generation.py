import re
import unicodedata
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from app.schemas.retrieval import RetrievalRequest
from app.schemas.retrieval_response import SourceCitation

MAX_CLAIMS = 12
MAX_CLAIM_LENGTH = 1200
MAX_ANSWER_LENGTH = 6000
MAX_EVIDENCE_QUOTE_LENGTH = 1200

AnswerLanguage = Literal["auto", "en", "bn", "hi"]
AnswerStatus = Literal["answered", "insufficient_evidence"]


class GenerationRequest(RetrievalRequest):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    answer_language: AnswerLanguage = "auto"


class EvidenceReference(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    citation_id: str = Field(
        strict=True,
        pattern=r"^S(?:[1-9]|1[0-9]|20)$",
    )

    quote: str = Field(
        strict=True,
        min_length=1,
        max_length=MAX_EVIDENCE_QUOTE_LENGTH,
    )

    @field_validator("quote")
    @classmethod
    def validate_quote(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("EMPTY_EVIDENCE_QUOTE")

        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("INVALID_EVIDENCE_ENCODING") from None

        if any(
            unicodedata.category(char) == "Cc" and char not in "\t\r\n"
            for char in value
        ):
            raise ValueError("INVALID_EVIDENCE_CHARACTER")

        # Preserve the exact quote for source matching.
        return value


class AnswerClaim(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    text: str = Field(
        strict=True,
        min_length=1,
        max_length=MAX_CLAIM_LENGTH,
    )

    evidence: tuple[EvidenceReference, ...] = Field(
        min_length=1,
        max_length=20,
    )

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("EMPTY_ANSWER_CLAIM")

        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("INVALID_ANSWER_ENCODING") from None

        if any(unicodedata.category(char) == "Cc" for char in value):
            raise ValueError("INVALID_ANSWER_CHARACTER")

        if re.search(
            r"\[\s*S\s*[0-9]+\s*\]",
            value,
            flags=re.IGNORECASE,
        ):
            raise ValueError("INLINE_CITATION_NOT_ALLOWED")

        return value

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        ids = [item.citation_id for item in self.evidence]

        if len(ids) != len(set(ids)):
            raise ValueError("DUPLICATE_CLAIM_CITATIONS")

        return self


class GeneratedDraft(BaseModel):
    """Untrusted structured output from the model."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )

    status: AnswerStatus

    claims: tuple[AnswerClaim, ...] = Field(
        max_length=MAX_CLAIMS,
    )

    @model_validator(mode="after")
    def validate_draft(self) -> Self:
        if self.status == "answered" and not self.claims:
            raise ValueError("ANSWER_REQUIRES_CLAIMS")

        if self.status == "insufficient_evidence" and self.claims:
            raise ValueError("ABSTENTION_REQUIRES_EMPTY_CLAIMS")

        if sum(len(claim.text) for claim in self.claims) > MAX_ANSWER_LENGTH:
            raise ValueError("ANSWER_LENGTH_EXCEEDED")

        return self


class GenerationResponse(GeneratedDraft):
    """API response with server-resolved citation metadata."""

    citations: tuple[SourceCitation, ...] = Field(
        max_length=20,
    )

    @model_validator(mode="after")
    def validate_citations(self) -> Self:
        provided = [citation.citation_id for citation in self.citations]

        if len(provided) != len(set(provided)):
            raise ValueError("DUPLICATE_RESPONSE_CITATIONS")

        used = {
            evidence.citation_id for claim in self.claims for evidence in claim.evidence
        }

        if used != set(provided):
            raise ValueError("RESPONSE_CITATION_MISMATCH")

        return self

    @computed_field
    @property
    def answer(self) -> str | None:
        if self.status == "insufficient_evidence":
            return None

        paragraphs = []

        for claim in self.claims:
            references = " ".join(f"[{item.citation_id}]" for item in claim.evidence)

            paragraphs.append(f"{claim.text} {references}")

        return "\n\n".join(paragraphs)
