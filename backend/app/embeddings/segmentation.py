import hashlib
from dataclasses import dataclass
from typing import Any

from app.embeddings.profile import (
    EMBEDDING_PROFILE,
    EmbeddingProfileSpec,
)

MAX_CHUNK_CHARACTERS = 4000


@dataclass(frozen=True, slots=True)
class EmbeddingSegment:
    segment_index: int
    start_char: int
    end_char: int
    text: str
    sha256: str
    token_count: int


def _encode(
    tokenizer: Any,
    value: str,
    prefix: str,
) -> tuple[int, tuple[tuple[int, int], ...]]:
    encoded = tokenizer(
        prefix + value,
        add_special_tokens=True,
        truncation=False,
        return_offsets_mapping=True,
        verbose=False,
    )

    count = len(encoded["input_ids"])

    offsets = tuple((int(start), int(end)) for start, end in encoded["offset_mapping"])

    if count != len(offsets) or count < 1:
        raise ValueError("INVALID_TOKENIZER_OUTPUT")

    total_length = len(prefix) + len(value)

    if any(not 0 <= start <= end <= total_length for start, end in offsets):
        raise ValueError("INVALID_TOKENIZER_OFFSETS")

    return count, offsets


def _fit_segment(
    tokenizer: Any,
    remaining: str,
    profile: EmbeddingProfileSpec,
) -> tuple[int, int, tuple[tuple[int, int], ...]]:
    end = len(remaining)
    budget = profile.segment_token_budget
    prefix = profile.passage_prefix

    while True:
        count, offsets = _encode(
            tokenizer,
            remaining[:end],
            prefix,
        )

        if count <= budget:
            return end, count, offsets

        if end == 1:
            raise ValueError("TOKEN_BUDGET_TOO_SMALL")

        candidate = max(
            (
                stop - len(prefix)
                for _, stop in offsets[: budget - 1]
                if stop > len(prefix)
            ),
            default=1,
        )

        if 0 < candidate < end:
            end = candidate
        else:
            end = max(1, end // 2)


def _next_start(
    start: int,
    end: int,
    offsets: tuple[tuple[int, int], ...],
    profile: EmbeddingProfileSpec,
) -> int:
    overlap = profile.segment_overlap_tokens

    if overlap == 0:
        return end

    prefix_length = len(profile.passage_prefix)

    body_starts = [
        max(0, left - prefix_length)
        for left, right in offsets
        if right > prefix_length and right > left
    ]

    if len(body_starts) <= overlap:
        return end

    candidate = start + body_starts[-overlap]

    if not start < candidate < end:
        return end

    return candidate


def plan_segments(
    text: str,
    tokenizer: Any,
    profile: EmbeddingProfileSpec = EMBEDDING_PROFILE,
) -> tuple[EmbeddingSegment, ...]:
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text) > MAX_CHUNK_CHARACTERS
        or chr(0) in text
    ):
        raise ValueError("INVALID_CHUNK_TEXT")

    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("INVALID_CHUNK_TEXT") from exc

    if not getattr(tokenizer, "is_fast", False):
        raise ValueError("FAST_TOKENIZER_REQUIRED")

    if not (
        2 <= profile.segment_token_budget <= profile.max_tokens <= 512
        and 0 <= profile.segment_overlap_tokens < profile.segment_token_budget
    ):
        raise ValueError("INVALID_SEGMENT_POLICY")

    segments = []
    start = 0
    previous_end = 0

    while start < len(text):
        length, count, offsets = _fit_segment(
            tokenizer,
            text[start:],
            profile,
        )

        end = start + length

        if end <= previous_end:
            start = previous_end
            continue

        value = text[start:end]

        segments.append(
            EmbeddingSegment(
                segment_index=len(segments) + 1,
                start_char=start,
                end_char=end,
                text=value,
                sha256=hashlib.sha256(value.encode("utf-8")).hexdigest(),
                token_count=count,
            )
        )

        previous_end = end

        if end == len(text):
            break

        start = _next_start(
            start,
            end,
            offsets,
            profile,
        )

    return tuple(segments)
