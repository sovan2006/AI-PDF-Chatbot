from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeVar
from uuid import UUID

from app.retrieval.dense import DenseHit
from app.retrieval.settings import MAX_TOP_K
from app.retrieval.sparse import SparseHit

HitT = TypeVar("HitT", DenseHit, SparseHit)

ChunkKey = tuple[UUID, int]


@dataclass(frozen=True, slots=True)
class HybridHit:
    document_id: UUID
    chunk_index: int
    rrf_score: float
    dense_rank: int | None
    sparse_rank: int | None
    dense: DenseHit | None
    sparse: SparseHit | None

    @property
    def passage(self) -> DenseHit | SparseHit:
        if self.dense is not None:
            return self.dense

        assert self.sparse is not None
        return self.sparse


def _rank_unique(
    hits: Sequence[HitT],
) -> dict[ChunkKey, tuple[int, HitT]]:
    ranked: dict[ChunkKey, tuple[int, HitT]] = {}

    for hit in hits:
        key = (hit.document_id, hit.chunk_index)

        if key in ranked:
            if ranked[key][1] != hit:
                raise ValueError("CONFLICTING_DUPLICATE_CANDIDATE")

            continue

        ranked[key] = (len(ranked) + 1, hit)

    return ranked


def _passage_signature(hit: DenseHit | SparseHit) -> tuple:
    return (
        hit.document_id,
        hit.original_filename,
        hit.chunk_index,
        hit.page_number,
        hit.chunk_start_char,
        hit.chunk_end_char,
        hit.text,
        hit.text_source,
        hit.normalization_status,
    )


def fuse_results(
    dense: Sequence[DenseHit],
    sparse: Sequence[SparseHit],
    *,
    k: int = 60,
    limit: int = 5,
) -> tuple[HybridHit, ...]:
    if type(k) is not int or not 1 <= k <= 1000:
        raise ValueError("INVALID_RRF_CONSTANT")

    if type(limit) is not int or not 1 <= limit <= MAX_TOP_K:
        raise ValueError("INVALID_FUSION_LIMIT")

    if len(dense) > 200 or len(sparse) > 200:
        raise ValueError("FUSION_CANDIDATE_LIMIT_EXCEEDED")

    dense_ranks = _rank_unique(dense)
    sparse_ranks = _rank_unique(sparse)

    results = []

    for key in dense_ranks.keys() | sparse_ranks.keys():
        dense_rank, dense_hit = dense_ranks.get(key, (None, None))

        sparse_rank, sparse_hit = sparse_ranks.get(key, (None, None))

        if (
            dense_hit is not None
            and sparse_hit is not None
            and _passage_signature(dense_hit) != _passage_signature(sparse_hit)
        ):
            raise ValueError("RETRIEVAL_CANDIDATE_MISMATCH")

        score = sum(
            1.0 / (k + rank) for rank in (dense_rank, sparse_rank) if rank is not None
        )

        results.append(
            HybridHit(
                document_id=key[0],
                chunk_index=key[1],
                rrf_score=score,
                dense_rank=dense_rank,
                sparse_rank=sparse_rank,
                dense=dense_hit,
                sparse=sparse_hit,
            )
        )

    results.sort(
        key=lambda hit: (
            -hit.rrf_score,
            hit.document_id,
            hit.chunk_index,
        )
    )

    return tuple(results[:limit])
