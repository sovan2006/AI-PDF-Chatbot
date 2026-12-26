from dataclasses import replace
from uuid import UUID

import pytest

from app.retrieval.context import select_context
from app.retrieval.dense import DenseHit
from app.retrieval.fusion import HybridHit
from app.retrieval.sparse import SparseHit

DOCUMENT_ID = UUID(int=1)


def count_words(text):
    return len(text.split())


def make_hit(
    index,
    text,
    *,
    start=0,
    page=1,
    document_id=DOCUMENT_ID,
    segment=None,
):
    common = {
        "document_id": document_id,
        "original_filename": "test.pdf",
        "chunk_index": index,
        "page_number": page,
        "chunk_start_char": start,
        "chunk_end_char": start + len(text),
        "text": text,
        "text_source": "native",
        "normalization_status": "usable",
    }

    sparse = SparseHit(
        **common,
        score=0.5,
    )

    dense = None

    if segment is not None:
        dense = DenseHit(
            **common,
            segment_index=1,
            segment_start_char=segment[0],
            segment_end_char=segment[1],
            distance=0.1,
        )

    return HybridHit(
        document_id=document_id,
        chunk_index=index,
        rrf_score=0.02,
        dense_rank=1 if dense is not None else None,
        sparse_rank=1,
        dense=dense,
        sparse=sparse,
    )


def test_context_selection():
    hits = (
        make_hit(1, "Machine learning"),
        make_hit(2, "Neural networks", page=2),
    )

    result = select_context(
        hits,
        count_words,
        max_tokens=10,
    )

    assert len(result.passages) == 2
    assert result.total_tokens == 4
    assert result.remaining_tokens == 6


def test_overlapping_chunks():
    hits = (
        make_hit(1, "alpha beta "),
        make_hit(2, "beta gamma", start=6),
    )

    result = select_context(hits, count_words)

    assert len(result.passages) == 2

    assert result.passages[0].text == "alpha beta "
    assert result.passages[1].text == "gamma"

    assert result.passages[1].start_char == 11
    assert result.passages[1].end_char == 16

    assert result.total_tokens == 3


def test_fully_duplicate_range():
    hits = (
        make_hit(1, "machine learning"),
        make_hit(2, "machine learning"),
    )

    result = select_context(hits, count_words)

    assert len(result.passages) == 1
    assert result.total_tokens == 2


def test_different_pages_not_deduplicated():
    hits = (
        make_hit(1, "machine learning", page=1),
        make_hit(2, "machine learning", page=2),
    )

    result = select_context(hits, count_words)

    assert len(result.passages) == 2


def test_different_documents_not_deduplicated():
    hits = (
        make_hit(1, "machine learning"),
        make_hit(
            1,
            "machine learning",
            document_id=UUID(int=2),
        ),
    )

    result = select_context(hits, count_words)

    assert len(result.passages) == 2


def test_multiple_uncovered_ranges():
    hits = (
        make_hit(1, "beta ", start=6),
        make_hit(2, "alpha beta gamma"),
    )

    result = select_context(hits, count_words)

    assert [p.text for p in result.passages] == [
        "beta ",
        "alpha ",
        "gamma",
    ]


def test_best_dense_segment_fallback():
    text = "alpha beta gamma delta"

    hits = (
        make_hit(
            1,
            text,
            segment=(11, 16),
        ),
    )

    result = select_context(
        hits,
        count_words,
        max_tokens=1,
    )

    assert len(result.passages) == 1

    passage = result.passages[0]

    assert passage.text == "gamma"
    assert passage.start_char == 11
    assert passage.end_char == 16

    assert result.total_tokens == 1


def test_skip_oversized_sparse_candidate():
    hits = (
        make_hit(1, "alpha beta gamma"),
        make_hit(2, "delta", page=2),
    )

    result = select_context(
        hits,
        count_words,
        max_tokens=1,
    )

    assert len(result.passages) == 1
    assert result.passages[0].chunk_index == 2


def test_exact_budget():
    hits = (
        make_hit(1, "alpha beta"),
        make_hit(2, "gamma", page=2),
    )

    result = select_context(
        hits,
        count_words,
        max_tokens=2,
    )

    assert len(result.passages) == 1
    assert result.remaining_tokens == 0


def test_passage_limit():
    hits = (
        make_hit(1, "beta ", start=6),
        make_hit(2, "alpha beta gamma"),
    )

    result = select_context(
        hits,
        count_words,
        max_passages=2,
    )

    assert len(result.passages) == 2


def test_blank_text_is_skipped():
    result = select_context(
        (make_hit(1, "   "),),
        count_words,
    )

    assert result.passages == ()


def test_zero_tokens_is_skipped():
    result = select_context(
        (make_hit(1, "alpha"),),
        lambda _: 0,
    )

    assert result.passages == ()


@pytest.mark.parametrize("text", ["বাংলা ভাষা", "हिंदी भाषा"])
def test_multilingual_text_preserved(text):
    hit = make_hit(1, text, start=10)

    result = select_context((hit,), count_words)

    passage = result.passages[0]

    assert passage.text == text
    assert passage.start_char == 10
    assert passage.end_char == 10 + len(text)


def test_invalid_source_offsets():
    hit = make_hit(1, "alpha beta")

    hit = replace(
        hit,
        sparse=replace(
            hit.sparse,
            chunk_end_char=100,
        ),
    )

    with pytest.raises(
        ValueError,
        match="INVALID_CONTEXT_SOURCE_OFFSETS",
    ):
        select_context((hit,), count_words)


def test_invalid_segment_offsets():
    hit = make_hit(
        1,
        "alpha beta",
        segment=(0, 100),
    )

    with pytest.raises(
        ValueError,
        match="INVALID_CONTEXT_SEGMENT_OFFSETS",
    ):
        select_context((hit,), count_words)


@pytest.mark.parametrize("count", [-1, True, 1.5, None])
def test_invalid_token_counter(count):
    with pytest.raises(
        ValueError,
        match="INVALID_CONTEXT_TOKEN_COUNT",
    ):
        select_context(
            (make_hit(1, "alpha"),),
            lambda _: count,
        )


@pytest.mark.parametrize("budget", [0, 8193, True, 1.5])
def test_invalid_token_budget(budget):
    with pytest.raises(
        ValueError,
        match="INVALID_CONTEXT_TOKEN_BUDGET",
    ):
        select_context((), count_words, max_tokens=budget)


@pytest.mark.parametrize("limit", [0, 21, True, 1.5])
def test_invalid_passage_limit(limit):
    with pytest.raises(
        ValueError,
        match="INVALID_CONTEXT_PASSAGE_LIMIT",
    ):
        select_context((), count_words, max_passages=limit)


def test_candidate_limit():
    hits = tuple(make_hit(i, "alpha", page=i) for i in range(1, 22))

    with pytest.raises(
        ValueError,
        match="CONTEXT_CANDIDATE_LIMIT_EXCEEDED",
    ):
        select_context(hits, count_words)


def test_empty_context():
    result = select_context(
        (),
        count_words,
        max_tokens=100,
    )

    assert result.passages == ()
    assert result.total_tokens == 0
    assert result.remaining_tokens == 100


def test_nonoverlapping_later_range():
    hits = (
        make_hit(1, "alpha", start=0),
        make_hit(2, "beta", start=10),
    )

    result = select_context(hits, count_words)

    assert [p.text for p in result.passages] == [
        "alpha",
        "beta",
    ]


def test_nonoverlapping_earlier_range():
    hits = (
        make_hit(1, "beta", start=10),
        make_hit(2, "alpha", start=0),
    )

    result = select_context(hits, count_words)

    assert [p.text for p in result.passages] == [
        "beta",
        "alpha",
    ]
