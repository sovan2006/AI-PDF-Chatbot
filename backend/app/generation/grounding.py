import json
from collections.abc import Callable
from typing import Literal

from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationOutput,
    InvalidGenerationPrompt,
)
from app.generation.prompt import PreparedPrompt
from app.generation.provider import GenerationPrompt
from app.retrieval.settings import MAX_TOP_K
from app.schemas.generation import (
    AnswerClaim,
    GeneratedDraft,
    GenerationResponse,
)
from app.schemas.retrieval_response import RetrievedPassage

GroundingDecision = Literal[
    "supported",
    "unsupported",
    "uncertain",
]

ClaimVerifier = Callable[
    [AnswerClaim, tuple[RetrievedPassage, ...]],
    GroundingDecision,
]


def verify_extractive_claim(
    claim: AnswerClaim,
    sources: tuple[RetrievedPassage, ...],
) -> GroundingDecision:
    """
    Conservative fallback for directly extracted answers.

    Does not establish semantic entailment or factual truth.
    """

    if all(claim.text == reference.quote.strip() for reference in claim.evidence):
        return "supported"

    return "unsupported"


def verify_reflowed_extractive_claim(
    claim: AnswerClaim,
    sources: tuple[RetrievedPassage, ...],
) -> GroundingDecision:
    """Accept claims matching their exact source quote modulo PDF whitespace."""

    if all(
        " ".join(claim.text.split()) == " ".join(reference.quote.split())
        for reference in claim.evidence
    ):
        return "supported"

    return "unsupported"


def _source_map(
    prepared: PreparedPrompt,
) -> dict[str, RetrievedPassage]:
    if (
        not isinstance(prepared, PreparedPrompt)
        or not isinstance(prepared.prompt, GenerationPrompt)
        or not isinstance(prepared.passages, tuple)
        or not 1 <= len(prepared.passages) <= MAX_TOP_K
    ):
        raise InvalidGenerationPrompt("INVALID_PREPARED_GENERATION_CONTEXT")

    sources = {}

    for passage in prepared.passages:
        if not isinstance(passage, RetrievedPassage):
            raise InvalidGenerationPrompt("INVALID_PREPARED_GENERATION_SOURCE")

        citation_id = passage.citation.citation_id

        if citation_id in sources:
            raise InvalidGenerationPrompt("DUPLICATE_GENERATION_SOURCE")

        sources[citation_id] = passage

    try:
        payload = json.loads(prepared.prompt.user)

    except (ValueError, TypeError, RecursionError):
        raise InvalidGenerationPrompt("INVALID_PREPARED_GENERATION_CONTEXT") from None

    expected = [
        {
            "citation_id": passage.citation.citation_id,
            "text": passage.text,
        }
        for passage in prepared.passages
    ]

    if not isinstance(payload, dict) or payload.get("sources") != expected:
        raise InvalidGenerationPrompt("GENERATION_CONTEXT_SOURCE_MISMATCH")

    return sources


def verify_grounded_draft(
    draft: GeneratedDraft,
    prepared: PreparedPrompt,
    *,
    verifier: ClaimVerifier = verify_extractive_claim,
) -> GenerationResponse:
    if not isinstance(draft, GeneratedDraft):
        raise InvalidGenerationOutput("INVALID_GENERATION_DRAFT")

    sources = _source_map(prepared)

    if draft.status == "insufficient_evidence":
        return GenerationResponse(
            status="insufficient_evidence",
            claims=(),
            citations=(),
        )

    used = set()
    verification_items = []

    # Validate all provenance before invoking a verifier.
    for claim in draft.claims:
        cited_sources = []

        for evidence in claim.evidence:
            passage = sources.get(evidence.citation_id)

            if passage is None:
                raise InvalidGenerationOutput("UNKNOWN_GENERATION_CITATION")

            if evidence.quote not in passage.text:
                raise InvalidGenerationOutput("GENERATION_EVIDENCE_QUOTE_MISMATCH")

            cited_sources.append(passage)
            used.add(evidence.citation_id)

        verification_items.append((claim, tuple(cited_sources)))

    for claim, cited_sources in verification_items:
        try:
            decision = verifier(
                claim,
                cited_sources,
            )

        except Exception:
            raise GenerationUnavailableError(
                "GENERATION_GROUNDING_VERIFIER_UNAVAILABLE"
            ) from None

        if decision not in (
            "supported",
            "unsupported",
            "uncertain",
        ):
            raise GenerationUnavailableError("INVALID_GROUNDING_DECISION")

        if decision != "supported":
            raise InvalidGenerationOutput("GENERATION_CLAIM_NOT_SUPPORTED")

    citations = tuple(
        passage.citation
        for passage in prepared.passages
        if passage.citation.citation_id in used
    )

    return GenerationResponse(
        status="answered",
        claims=draft.claims,
        citations=citations,
    )
