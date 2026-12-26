from dataclasses import replace
from uuid import UUID

import pytest

from app.retrieval.dense import DenseHit
from app.retrieval.fusion import fuse_results
from app.retrieval.sparse import SparseHit

DOCUMENT_ID = UUID(int=1)


def common(index, document_id=DOCUMENT_ID):
    text = f"Machine learning passage {index}"

    return {
        "document_id": document_id,
        "original_filename": "test.pdf",
        "chunk_index": index,
        "page_number": 1,
        "chunk_start_char": 0,
        "chunk_end_char": len(text),
        "text": text,
        "text_source": "native",
        "normalization_status": "usable",
    }


def dense_hit(index, document_id=DOCUMENT_ID):
    values = common(index, document_id)

    return DenseHit(
        **values,
        segment_index=1,
        segment_start_char=0,
        segment_end_char=len(values["text"]),
        distance=0.15,
    )


def sparse_hit(index, document_id=DOCUMENT_ID):
    return SparseHit(
        **common(index, document_id),
        score=0.6,
    )


def test_rrf_formula():
    dense = (dense_hit(1), dense_hit(2))
    sparse = (sparse_hit(2), sparse_hit(1))

    result = fuse_results(dense, sparse)

    expected = 1 / 61 + 1 / 62

    assert len(result) == 2

    assert all(hit.rrf_score == pytest.approx(expected) for hit in result)


def test_shared_candidate_is_promoted():
    dense = (dense_hit(1), dense_hit(2))
    sparse = (sparse_hit(2), sparse_hit(3))

    result = fuse_results(dense, sparse)

    assert result[0].chunk_index == 2

    assert result[0].dense_rank == 2
    assert result[0].sparse_rank == 1

    assert result[0].rrf_score == pytest.approx(1 / 62 + 1 / 61)


def test_dense_only_results():
    result = fuse_results(
        (dense_hit(1), dense_hit(2)),
        (),
    )

    assert [hit.chunk_index for hit in result] == [1, 2]

    assert result[0].dense_rank == 1
    assert result[0].sparse_rank is None

    assert result[0].rrf_score == pytest.approx(1 / 61)


def test_sparse_only_results():
    result = fuse_results(
        (),
        (sparse_hit(2), sparse_hit(1)),
    )

    assert [hit.chunk_index for hit in result] == [2, 1]

    assert result[0].dense_rank is None
    assert result[0].sparse_rank == 1


def test_empty_results():
    assert fuse_results((), ()) == ()


def test_duplicate_results_do_not_inflate_scores():
    candidate = dense_hit(1)

    result = fuse_results(
        (candidate, candidate, dense_hit(2)),
        (),
    )

    assert len(result) == 2

    assert result[0].rrf_score == pytest.approx(1 / 61)
    assert result[1].dense_rank == 2


def test_sparse_duplicates():
    candidate = sparse_hit(1)

    result = fuse_results(
        (),
        (candidate, candidate),
    )

    assert len(result) == 1
    assert result[0].rrf_score == pytest.approx(1 / 61)


def test_conflicting_duplicate_rejected():
    first = dense_hit(1)
    second = replace(first, distance=0.8)

    with pytest.raises(
        ValueError,
        match="CONFLICTING_DUPLICATE_CANDIDATE",
    ):
        fuse_results((first, second), ())


def test_cross_channel_metadata_conflict():
    dense = dense_hit(1)

    sparse = replace(
        sparse_hit(1),
        text="Changed content",
    )

    with pytest.raises(
        ValueError,
        match="RETRIEVAL_CANDIDATE_MISMATCH",
    ):
        fuse_results((dense,), (sparse,))


def test_preserves_document_identity():
    other = UUID(int=2)

    result = fuse_results(
        (dense_hit(1), dense_hit(1, other)),
        (),
    )

    assert len(result) == 2

    assert result[0].document_id == DOCUMENT_ID
    assert result[1].document_id == other


def test_retains_dense_segment():
    dense = dense_hit(1)
    sparse = sparse_hit(1)

    result = fuse_results((dense,), (sparse,))

    assert result[0].passage == dense
    assert result[0].dense.segment_index == 1
    assert result[0].sparse == sparse


def test_retains_sparse_passage():
    sparse = sparse_hit(1)

    result = fuse_results((), (sparse,))

    assert result[0].passage == sparse


def test_deterministic_ties():
    dense = (dense_hit(2), dense_hit(1))
    sparse = (sparse_hit(1), sparse_hit(2))

    first = fuse_results(dense, sparse)
    second = fuse_results(dense, sparse)

    assert first == second

    assert [hit.chunk_index for hit in first] == [1, 2]


def test_custom_rrf_constant():
    result = fuse_results(
        (dense_hit(1),),
        (sparse_hit(1),),
        k=10,
    )

    assert result[0].rrf_score == pytest.approx(2 / 11)


def test_output_limit():
    result = fuse_results(
        tuple(dense_hit(i) for i in range(1, 31)),
        (),
        limit=20,
    )

    assert len(result) == 20
    assert result[0].chunk_index == 1


@pytest.mark.parametrize("k", [0, 1001, True, 1.5])
def test_invalid_rrf_constant(k):
    with pytest.raises(ValueError, match="INVALID_RRF_CONSTANT"):
        fuse_results((), (), k=k)


@pytest.mark.parametrize("limit", [0, 21, True, 1.5])
def test_invalid_output_limit(limit):
    with pytest.raises(ValueError, match="INVALID_FUSION_LIMIT"):
        fuse_results((), (), limit=limit)


def test_dense_candidate_limit():
    candidates = tuple(dense_hit(i) for i in range(1, 202))

    with pytest.raises(
        ValueError,
        match="FUSION_CANDIDATE_LIMIT_EXCEEDED",
    ):
        fuse_results(candidates, ())


def test_sparse_candidate_limit():
    candidates = tuple(sparse_hit(i) for i in range(1, 202))

    with pytest.raises(
        ValueError,
        match="FUSION_CANDIDATE_LIMIT_EXCEEDED",
    ):
        fuse_results((), candidates)
