from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.retrieval.fusion import HybridHit
from app.retrieval.settings import MAX_TOP_K


@dataclass(frozen=True, slots=True)
class ContextPassage:
    document_id: UUID
    original_filename: str
    chunk_index: int
    page_number: int
    start_char: int
    end_char: int
    text: str
    text_source: str
    normalization_status: str
    token_count: int
    rrf_score: float
    dense_rank: int | None
    sparse_rank: int | None


@dataclass(frozen=True, slots=True)
class ContextSelection:
    passages: tuple[ContextPassage, ...]
    total_tokens: int
    token_budget: int

    @property
    def remaining_tokens(self) -> int:
        return self.token_budget - self.total_tokens


def _uncovered_ranges(
    start: int,
    end: int,
    used: Sequence[tuple[int, int]],
) -> list[tuple[int, int]]:
    ranges = []
    cursor = start

    for used_start, used_end in sorted(used):
        if used_end <= cursor:
            continue

        if used_start >= end:
            break

        if used_start > cursor:
            ranges.append((cursor, min(used_start, end)))

        cursor = max(cursor, used_end)

        if cursor >= end:
            break

    if cursor < end:
        ranges.append((cursor, end))

    return ranges


def _choose_span(
    hit: HybridHit,
    start: int,
    end: int,
    remaining: int,
    count_tokens: Callable[[str], int],
) -> tuple[int, int, str, int] | None:
    passage = hit.passage

    options = [(start, end)]

    if hit.dense is not None:
        segment_start = max(
            start,
            passage.chunk_start_char + hit.dense.segment_start_char,
        )

        segment_end = min(
            end,
            passage.chunk_start_char + hit.dense.segment_end_char,
        )

        segment = (segment_start, segment_end)

        if segment_start < segment_end and segment != (start, end):
            options.append(segment)

    for left, right in options:
        text = passage.text[
            left - passage.chunk_start_char : right - passage.chunk_start_char
        ]

        if not text.strip():
            continue

        tokens = count_tokens(text)

        if type(tokens) is not int or tokens < 0:
            raise ValueError("INVALID_CONTEXT_TOKEN_COUNT")

        if 0 < tokens <= remaining:
            return left, right, text, tokens

    return None


def select_context(
    hits: Sequence[HybridHit],
    count_tokens: Callable[[str], int],
    *,
    max_tokens: int = 2048,
    max_passages: int = MAX_TOP_K,
) -> ContextSelection:
    if type(max_tokens) is not int or not 1 <= max_tokens <= 8192:
        raise ValueError("INVALID_CONTEXT_TOKEN_BUDGET")

    if type(max_passages) is not int or not 1 <= max_passages <= MAX_TOP_K:
        raise ValueError("INVALID_CONTEXT_PASSAGE_LIMIT")

    if len(hits) > MAX_TOP_K:
        raise ValueError("CONTEXT_CANDIDATE_LIMIT_EXCEEDED")

    selected: list[ContextPassage] = []
    used: dict[tuple[UUID, int], list[tuple[int, int]]] = {}

    total = 0

    for hit in hits:
        if total >= max_tokens or len(selected) >= max_passages:
            break

        passage = hit.passage

        if (
            passage.chunk_start_char < 0
            or passage.chunk_end_char <= passage.chunk_start_char
            or len(passage.text) != passage.chunk_end_char - passage.chunk_start_char
        ):
            raise ValueError("INVALID_CONTEXT_SOURCE_OFFSETS")

        if hit.dense is not None and not (
            0
            <= hit.dense.segment_start_char
            < hit.dense.segment_end_char
            <= len(passage.text)
        ):
            raise ValueError("INVALID_CONTEXT_SEGMENT_OFFSETS")

        key = (
            passage.document_id,
            passage.page_number,
        )

        used_ranges = used.setdefault(key, [])

        gaps = _uncovered_ranges(
            passage.chunk_start_char,
            passage.chunk_end_char,
            used_ranges,
        )

        for start, end in gaps:
            if total >= max_tokens or len(selected) >= max_passages:
                break

            chosen = _choose_span(
                hit,
                start,
                end,
                max_tokens - total,
                count_tokens,
            )

            if chosen is None:
                continue

            left, right, text, tokens = chosen

            selected.append(
                ContextPassage(
                    document_id=passage.document_id,
                    original_filename=passage.original_filename,
                    chunk_index=passage.chunk_index,
                    page_number=passage.page_number,
                    start_char=left,
                    end_char=right,
                    text=text,
                    text_source=passage.text_source,
                    normalization_status=passage.normalization_status,
                    token_count=tokens,
                    rrf_score=hit.rrf_score,
                    dense_rank=hit.dense_rank,
                    sparse_rank=hit.sparse_rank,
                )
            )

            used_ranges.append((left, right))
            total += tokens

    return ContextSelection(
        passages=tuple(selected),
        total_tokens=total,
        token_budget=max_tokens,
    )
