from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.generation import (
    AnswerClaim,
    EvidenceReference,
    GeneratedDraft,
    GenerationRequest,
    GenerationResponse,
)
from app.schemas.retrieval_response import SourceCitation


def evidence(citation_id="S1", quote="Machine learning uses data."):
    return EvidenceReference(
        citation_id=citation_id,
        quote=quote,
    )


def claim(text="Machine learning learns from data."):
    return AnswerClaim(
        text=text,
        evidence=(evidence(),),
    )


def citation(citation_id="S1"):
    return SourceCitation(
        citation_id=citation_id,
        document_id=uuid4(),
        original_filename="machine-learning.pdf",
        page_number=1,
        chunk_index=1,
        start_char=0,
        end_char=27,
        text_source="native",
        normalization_status="usable",
    )


@pytest.mark.parametrize(
    "language",
    ["auto", "en", "bn", "hi"],
)
def test_supported_languages(language):
    request = GenerationRequest(
        query="Explain machine learning",
        answer_language=language,
    )

    assert request.answer_language == language


def test_default_language():
    assert GenerationRequest(query="Explain AI").answer_language == "auto"


@pytest.mark.parametrize(
    "payload",
    [
        {"query": ""},
        {"query": "   "},
        {"query": "AI", "answer_language": "invalid"},
        {"query": "AI", "top_k": 0},
        {"query": "AI", "top_k": 21},
        {"query": "AI", "system_prompt": "override"},
        {"query": "AI", "temperature": 100},
    ],
)
def test_invalid_generation_request(payload):
    with pytest.raises(ValidationError):
        GenerationRequest.model_validate(payload)


@pytest.mark.parametrize(
    "citation_id",
    ["S0", "S21", "S01", "s1", "", "SOURCE1"],
)
def test_invalid_citation_id(citation_id):
    with pytest.raises(ValidationError):
        evidence(citation_id)


@pytest.mark.parametrize(
    "quote",
    ["", "   ", "\x00", "\ud800", "x" * 1201],
)
def test_invalid_quote(quote):
    with pytest.raises(ValidationError):
        evidence(quote=quote)


def test_preserve_exact_quote():
    quote = "  Original evidence\nবাংলা text  "

    assert evidence(quote=quote).quote == quote


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "\x00",
        "\ud800",
        "Unsupported claim [S1]",
        "Unsupported claim [s21]",
        "x" * 1201,
    ],
)
def test_invalid_claim(value):
    with pytest.raises(ValidationError):
        claim(value)


@pytest.mark.parametrize(
    "value",
    [
        "Machine learning uses data.",
        "মেশিন লার্নিং ডেটা ব্যবহার করে।",
        "मशीन लर्निंग डेटा का उपयोग करती है।",
    ],
)
def test_multilingual_claim(value):
    assert claim(value).text == value


def test_claim_requires_evidence():
    with pytest.raises(ValidationError):
        AnswerClaim(
            text="Unsupported answer",
            evidence=(),
        )


def test_duplicate_claim_citations():
    with pytest.raises(
        ValidationError,
        match="DUPLICATE_CLAIM_CITATIONS",
    ):
        AnswerClaim(
            text="Machine learning uses data.",
            evidence=(evidence(), evidence()),
        )


def test_valid_draft():
    result = GeneratedDraft(
        status="answered",
        claims=(claim(),),
    )

    assert len(result.claims) == 1


def test_answer_requires_claims():
    with pytest.raises(ValidationError):
        GeneratedDraft(
            status="answered",
            claims=(),
        )


def test_abstention_requires_empty_claims():
    with pytest.raises(ValidationError):
        GeneratedDraft(
            status="insufficient_evidence",
            claims=(claim(),),
        )


def test_answer_length_limit():
    with pytest.raises(
        ValidationError,
        match="ANSWER_LENGTH_EXCEEDED",
    ):
        GeneratedDraft(
            status="answered",
            claims=tuple(claim("x" * 1100) for _ in range(6)),
        )


def test_claim_count_limit():
    with pytest.raises(ValidationError):
        GeneratedDraft(
            status="answered",
            claims=tuple(claim() for _ in range(13)),
        )


def test_response_answer():
    response = GenerationResponse(
        status="answered",
        claims=(claim(),),
        citations=(citation(),),
    )

    assert response.answer == ("Machine learning learns from data. [S1]")

    assert response.model_dump()["answer"] == response.answer


def test_multiple_citations():
    item = AnswerClaim(
        text="Machine learning uses data.",
        evidence=(
            evidence("S1"),
            evidence("S3"),
        ),
    )

    response = GenerationResponse(
        status="answered",
        claims=(item,),
        citations=(
            citation("S1"),
            citation("S3"),
        ),
    )

    assert response.answer.endswith("[S1] [S3]")


def test_abstention_response():
    response = GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    )

    assert response.answer is None


@pytest.mark.parametrize(
    "ids",
    [
        (),
        ("S2",),
        ("S1", "S2"),
    ],
)
def test_response_citation_mismatch(ids):
    with pytest.raises(
        ValidationError,
        match="RESPONSE_CITATION_MISMATCH",
    ):
        GenerationResponse(
            status="answered",
            claims=(claim(),),
            citations=tuple(citation(item) for item in ids),
        )


def test_duplicate_response_citations():
    with pytest.raises(
        ValidationError,
        match="DUPLICATE_RESPONSE_CITATIONS",
    ):
        GenerationResponse(
            status="answered",
            claims=(claim(),),
            citations=(citation(), citation()),
        )


def test_model_cannot_supply_source_metadata():
    with pytest.raises(ValidationError):
        GeneratedDraft.model_validate(
            {
                "status": "answered",
                "claims": [
                    claim().model_dump(),
                ],
                "citations": [
                    citation().model_dump(),
                ],
            }
        )


def test_defensive_evidence_encoding_validation():
    with pytest.raises(
        ValueError,
        match="INVALID_EVIDENCE_ENCODING",
    ):
        EvidenceReference.validate_quote("\ud800")


def test_defensive_answer_encoding_validation():
    with pytest.raises(
        ValueError,
        match="INVALID_ANSWER_ENCODING",
    ):
        AnswerClaim.validate_text("\ud800")
