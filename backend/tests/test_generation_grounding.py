from dataclasses import replace

import pytest
from test_generation_prompt import make_retrieval

from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationOutput,
    InvalidGenerationPrompt,
)
from app.generation.grounding import verify_grounded_draft
from app.generation.prompt import build_generation_prompt
from app.schemas.generation import (
    AnswerClaim,
    EvidenceReference,
    GeneratedDraft,
    GenerationRequest,
)


def make_claim(
    text="Machine learning uses data.",
    citation_id="S1",
    quote="Machine learning uses data.",
):
    return AnswerClaim(
        text=text,
        evidence=(
            EvidenceReference(
                citation_id=citation_id,
                quote=quote,
            ),
        ),
    )


def make_draft(*claims):
    return GeneratedDraft(
        status="answered",
        claims=claims,
    )


@pytest.fixture
def prepared():
    return build_generation_prompt(
        GenerationRequest(query="Explain machine learning"),
        make_retrieval(
            "Machine learning uses data.",
            "Supervised learning uses labels.",
        ),
    )


def test_extractive_answer(prepared):
    response = verify_grounded_draft(
        make_draft(make_claim()),
        prepared,
    )

    assert response.status == "answered"

    assert response.answer == ("Machine learning uses data. [S1]")

    assert response.citations == (prepared.passages[0].citation,)


def test_unknown_citation(prepared):
    with pytest.raises(
        InvalidGenerationOutput,
        match="UNKNOWN_GENERATION_CITATION",
    ):
        verify_grounded_draft(
            make_draft(make_claim(citation_id="S20")),
            prepared,
        )


@pytest.mark.parametrize(
    "quote",
    [
        "Machine learning predicts everything.",
        "machine learning uses data.",
        "Machine  learning uses data.",
        "Supervised learning uses labels.",
    ],
)
def test_fabricated_or_wrong_source_quote(
    prepared,
    quote,
):
    with pytest.raises(
        InvalidGenerationOutput,
        match="GENERATION_EVIDENCE_QUOTE_MISMATCH",
    ):
        verify_grounded_draft(
            make_draft(make_claim(quote=quote)),
            prepared,
        )


def test_partial_exact_quote(prepared):
    result = verify_grounded_draft(
        make_draft(
            make_claim(
                text="Machine learning",
                quote="Machine learning",
            )
        ),
        prepared,
    )

    assert result.answer == "Machine learning [S1]"


def test_unsupported_claim_with_valid_quote(prepared):
    with pytest.raises(
        InvalidGenerationOutput,
        match="GENERATION_CLAIM_NOT_SUPPORTED",
    ):
        verify_grounded_draft(
            make_draft(make_claim(text="Machine learning is always accurate.")),
            prepared,
        )


def test_custom_semantic_verifier(prepared):
    calls = []

    def verify(claim, sources):
        calls.append((claim, sources))
        return "supported"

    draft = make_draft(make_claim(text="Data is used in machine learning."))

    response = verify_grounded_draft(
        draft,
        prepared,
        verifier=verify,
    )

    assert response.answer == ("Data is used in machine learning. [S1]")

    assert calls == [
        (
            draft.claims[0],
            (prepared.passages[0],),
        )
    ]


@pytest.mark.parametrize(
    "decision",
    ["unsupported", "uncertain"],
)
def test_semantic_verifier_rejection(
    prepared,
    decision,
):
    with pytest.raises(
        InvalidGenerationOutput,
        match="GENERATION_CLAIM_NOT_SUPPORTED",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            prepared,
            verifier=lambda claim, sources: decision,
        )


@pytest.mark.parametrize(
    "decision",
    [None, True, 1, "maybe"],
)
def test_invalid_verifier_result(
    prepared,
    decision,
):
    with pytest.raises(
        GenerationUnavailableError,
        match="INVALID_GROUNDING_DECISION",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            prepared,
            verifier=lambda claim, sources: decision,
        )


def test_verifier_failure_sanitized(prepared):
    def fail(claim, sources):
        raise RuntimeError("private verifier failure")

    with pytest.raises(
        GenerationUnavailableError,
        match="^GENERATION_GROUNDING_VERIFIER_UNAVAILABLE$",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            prepared,
            verifier=fail,
        )


def test_abstention(prepared):
    def unexpected(claim, sources):
        pytest.fail("Verifier should not be called")

    result = verify_grounded_draft(
        GeneratedDraft(
            status="insufficient_evidence",
            claims=(),
        ),
        prepared,
        verifier=unexpected,
    )

    assert result.answer is None
    assert result.citations == ()


def test_trimmed_context_citation_rejected():
    context = build_generation_prompt(
        GenerationRequest(query="Explain AI"),
        make_retrieval(
            "Machine learning uses data.",
            "Supervised learning uses labels.",
        ),
        max_passages=1,
    )

    with pytest.raises(
        InvalidGenerationOutput,
        match="UNKNOWN_GENERATION_CITATION",
    ):
        verify_grounded_draft(
            make_draft(
                make_claim(
                    text="Supervised learning uses labels.",
                    citation_id="S2",
                    quote="Supervised learning uses labels.",
                )
            ),
            context,
        )


def test_all_provenance_verified_first(prepared):
    def unexpected(claim, sources):
        pytest.fail("Verifier must not be called")

    with pytest.raises(
        InvalidGenerationOutput,
        match="UNKNOWN_GENERATION_CITATION",
    ):
        verify_grounded_draft(
            make_draft(
                make_claim(),
                make_claim(citation_id="S3"),
            ),
            prepared,
            verifier=unexpected,
        )


def test_citations_resolved_in_source_order(prepared):
    first = make_claim(
        text="Supervised learning uses labels.",
        citation_id="S2",
        quote="Supervised learning uses labels.",
    )

    second = make_claim()

    result = verify_grounded_draft(
        make_draft(first, second),
        prepared,
    )

    assert tuple(item.citation_id for item in result.citations) == ("S1", "S2")


def test_invalid_draft(prepared):
    with pytest.raises(
        InvalidGenerationOutput,
        match="INVALID_GENERATION_DRAFT",
    ):
        verify_grounded_draft(None, prepared)


def test_invalid_context():
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_PREPARED_GENERATION_CONTEXT",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            None,
        )


def test_empty_context(prepared):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_PREPARED_GENERATION_CONTEXT",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            replace(prepared, passages=()),
        )


def test_invalid_source(prepared):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_PREPARED_GENERATION_SOURCE",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            replace(prepared, passages=(None,)),
        )


def test_duplicate_source(prepared):
    passage = prepared.passages[0]

    with pytest.raises(
        InvalidGenerationPrompt,
        match="DUPLICATE_GENERATION_SOURCE",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            replace(
                prepared,
                passages=(passage, passage),
            ),
        )


def test_invalid_prompt_json(prepared):
    context = replace(
        prepared,
        prompt=replace(
            prepared.prompt,
            user="invalid json",
        ),
    )

    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_PREPARED_GENERATION_CONTEXT",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            context,
        )


@pytest.mark.parametrize(
    "payload",
    ["{}", "[]", '{"sources":[]}'],
)
def test_mismatched_prompt_sources(
    prepared,
    payload,
):
    context = replace(
        prepared,
        prompt=replace(
            prepared.prompt,
            user=payload,
        ),
    )

    with pytest.raises(
        InvalidGenerationPrompt,
        match="GENERATION_CONTEXT_SOURCE_MISMATCH",
    ):
        verify_grounded_draft(
            make_draft(make_claim()),
            context,
        )


@pytest.mark.parametrize(
    "text",
    [
        "মেশিন লার্নিং ডেটা ব্যবহার করে।",
        "मशीन लर्निंग डेटा का उपयोग करती है।",
    ],
)
def test_multilingual_grounding(text):
    prepared = build_generation_prompt(
        GenerationRequest(query=text),
        make_retrieval(text),
    )

    response = verify_grounded_draft(
        make_draft(
            make_claim(
                text=text,
                quote=text,
            )
        ),
        prepared,
    )

    assert response.answer == f"{text} [S1]"
