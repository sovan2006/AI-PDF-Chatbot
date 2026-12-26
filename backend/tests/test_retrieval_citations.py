from dataclasses import replace
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.retrieval.citations import build_retrieval_response
from app.retrieval.context import ContextPassage, ContextSelection
from app.retrieval.hybrid import ContextSearchResult, HybridSearchResult
from app.schemas.retrieval_response import RetrievalResponse


def make_passage(
    text="Artificial intelligence",
    *,
    start=7,
    chunk=1,
    page=1,
    document_id=UUID(int=1),
):
    return ContextPassage(
        document_id=document_id,
        original_filename="research.pdf",
        chunk_index=chunk,
        page_number=page,
        start_char=start,
        end_char=start + len(text),
        text=text,
        text_source="native",
        normalization_status="usable",
        token_count=len(text.split()),
        rrf_score=0.03,
        dense_rank=1,
        sparse_rank=1,
    )


def make_result(*passages, budget=100):
    return ContextSearchResult(
        retrieval=HybridSearchResult(
            profile_id="a" * 64,
            dense_candidate_count=10,
            sparse_candidate_count=10,
            hits=(),
        ),
        context=ContextSelection(
            passages=tuple(passages),
            total_tokens=sum(p.token_count for p in passages),
            token_budget=budget,
        ),
    )


def test_citation_generation():
    passage = make_passage()

    response = build_retrieval_response(make_result(passage))
    retrieved = response.passages[0]

    assert retrieved.citation.citation_id == "S1"
    assert retrieved.citation.document_id == passage.document_id
    assert retrieved.citation.original_filename == "research.pdf"
    assert retrieved.citation.page_number == 1
    assert retrieved.citation.chunk_index == 1
    assert retrieved.citation.start_char == 7
    assert retrieved.citation.end_char == passage.end_char
    assert retrieved.citation.offset_basis == "normalized_page_text"
    assert retrieved.text == passage.text
    assert response.total_tokens == 2
    assert response.token_budget == 100


def test_multiple_citations():
    result = make_result(
        make_passage(),
        make_passage("Machine learning", start=100, chunk=2),
        make_passage("Deep learning", page=2, chunk=3),
    )

    response = build_retrieval_response(result)

    assert [p.citation.citation_id for p in response.passages] == ["S1", "S2", "S3"]

    assert response.total_tokens == 6


def test_empty_response():
    response = build_retrieval_response(make_result())

    assert response.passages == ()
    assert response.total_tokens == 0


@pytest.mark.parametrize(
    "text",
    [
        "Artificial intelligence",
        "কৃত্রিম বুদ্ধিমত্তা",
        "कृत्रिम बुद्धिमत्ता",
        "বাংলা English हिंदी",
    ],
)
def test_multilingual_text_preserved(text):
    response = build_retrieval_response(make_result(make_passage(text)))

    passage = response.passages[0]

    assert passage.text == text
    assert passage.citation.end_char - passage.citation.start_char == len(text)


def test_ocr_provenance():
    passage = replace(
        make_passage(),
        text_source="ocr",
        normalization_status="review",
    )

    response = build_retrieval_response(make_result(passage))

    assert response.passages[0].citation.text_source == "ocr"
    assert response.passages[0].citation.normalization_status == "review"


@pytest.mark.parametrize(
    "changes",
    [
        {"start_char": -1},
        {"end_char": 7},
        {"end_char": 8},
        {"page_number": 0},
        {"page_number": 501},
        {"chunk_index": 0},
        {"chunk_index": 20001},
        {"text_source": "unknown"},
        {"normalization_status": "empty"},
        {"rrf_score": float("nan")},
        {"rrf_score": 0},
        {"token_count": 0},
        {"dense_rank": 11},
        {"sparse_rank": 11},
        {"dense_rank": None, "sparse_rank": None},
    ],
)
def test_invalid_passage_rejected(changes):
    passage = replace(make_passage(), **changes)

    with pytest.raises(ValidationError):
        build_retrieval_response(make_result(passage))


def test_blank_passage_rejected():
    passage = replace(
        make_passage("   "),
        token_count=1,
    )

    with pytest.raises(ValidationError, match="EMPTY_CITATION_TEXT"):
        build_retrieval_response(make_result(passage))


def test_sparse_only_passage():
    passage = replace(make_passage(), dense_rank=None)
    response = build_retrieval_response(make_result(passage))

    assert response.passages[0].dense_rank is None


def test_dense_only_passage():
    passage = replace(make_passage(), sparse_rank=None)
    response = build_retrieval_response(make_result(passage))

    assert response.passages[0].sparse_rank is None


def test_overlapping_citations_rejected():
    result = make_result(
        make_passage("alpha beta", start=0),
        make_passage("beta gamma", start=6, chunk=2),
    )

    with pytest.raises(ValidationError, match="OVERLAPPING_CITATIONS"):
        build_retrieval_response(result)


def test_same_offsets_different_documents_allowed():
    result = make_result(
        make_passage(document_id=UUID(int=1)),
        make_passage(document_id=UUID(int=2)),
    )

    assert len(build_retrieval_response(result).passages) == 2


def test_adjacent_citations_allowed():
    result = make_result(
        make_passage("alpha", start=0),
        make_passage("beta", start=5, chunk=2),
    )

    assert len(build_retrieval_response(result).passages) == 2


def test_token_budget_exceeded():
    result = make_result(make_passage(), budget=1)

    with pytest.raises(ValidationError, match="CONTEXT_BUDGET_EXCEEDED"):
        build_retrieval_response(result)


def test_invalid_token_total():
    result = make_result(make_passage())

    result = replace(
        result,
        context=replace(result.context, total_tokens=1),
    )

    with pytest.raises(ValidationError, match="INVALID_CONTEXT_TOKEN_TOTAL"):
        build_retrieval_response(result)


def test_duplicate_citation_ids():
    response = build_retrieval_response(
        make_result(
            make_passage(),
            make_passage(start=100, chunk=2),
        )
    ).model_dump()

    response["passages"][1]["citation"]["citation_id"] = "S1"

    with pytest.raises(ValidationError, match="INVALID_CITATION_SEQUENCE"):
        RetrievalResponse.model_validate(response)


def test_response_json_roundtrip():
    response = build_retrieval_response(make_result(make_passage()))

    restored = RetrievalResponse.model_validate_json(response.model_dump_json())

    assert restored == response


def test_response_does_not_expose_vectors():
    response = build_retrieval_response(make_result(make_passage()))

    payload = response.model_dump_json()

    assert '"vector"' not in payload
    assert '"storage_key"' not in payload
    assert '"database_url"' not in payload
