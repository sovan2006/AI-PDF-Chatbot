"""Deterministic, page-aware multilingual document chunking."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.documents.ocr_pipeline import ProcessedPage


CHUNKING_VERSION = 1

MAX_PAGES = 500
MAX_PAGE_CHARACTERS = 200_000
MAX_DOCUMENT_CHARACTERS = 2_000_000
MAX_CHUNKS = 20_000

INVALID_STORAGE_TEXT = re.compile(r"[\x00\ud800-\udfff]")


@dataclass(frozen=True, slots=True)
class ChunkingPolicy:
    max_characters: int = 1000
    overlap_characters: int = 150

    def __post_init__(self) -> None:
        if (
            type(self.max_characters) is not int
            or not 256 <= self.max_characters <= 4000
        ):
            raise ValueError("INVALID_CHUNK_SIZE")

        if (
            type(self.overlap_characters) is not int
            or not 0 <= self.overlap_characters <= self.max_characters // 4
        ):
            raise ValueError("INVALID_CHUNK_OVERLAP")


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    chunk_index: int
    page_number: int
    page_chunk_index: int

    start_char: int
    end_char: int

    text: str
    sha256: str

    text_source: str
    normalization_status: str

    chunking_version: int = CHUNKING_VERSION

    @property
    def character_count(self) -> int:
        return self.end_char - self.start_char


def _validate_pages(
    pages: Sequence[ProcessedPage],
) -> None:
    if not 1 <= len(pages) <= MAX_PAGES:
        raise ValueError("INVALID_PAGE_COUNT")

    total_characters = 0

    for expected_number, page in enumerate(
        pages,
        start=1,
    ):
        if type(page.page_number) is not int or page.page_number != expected_number:
            raise ValueError("INVALID_PAGE_SEQUENCE")

        text = page.normalized_text

        if not isinstance(text, str):
            raise ValueError("INVALID_PAGE_TEXT")

        if len(text) > MAX_PAGE_CHARACTERS:
            raise ValueError("PAGE_TEXT_LIMIT_EXCEEDED")

        total_characters += len(text)

        if total_characters > MAX_DOCUMENT_CHARACTERS:
            raise ValueError("TOTAL_TEXT_LIMIT_EXCEEDED")

        if not text.strip() or INVALID_STORAGE_TEXT.search(text):
            raise ValueError("INVALID_PAGE_TEXT")

        if page.normalization_status not in {
            "usable",
            "review",
        }:
            raise ValueError("PAGE_NOT_READY_FOR_CHUNKING")

        if (page.text_source, page.ocr_status) not in {
            ("native", "not_required"),
            ("ocr", "recognized"),
        }:
            raise ValueError("INVALID_PAGE_PROVENANCE")


def _choose_end(
    text: str,
    start: int,
    length: int,
    policy: ChunkingPolicy,
) -> int:
    hard_end = min(
        start + policy.max_characters,
        length,
    )

    if hard_end == length:
        return hard_end

    # Prefer natural boundaries within the final quarter
    # of the chunk while maintaining forward progress.
    minimum_end = start + (policy.max_characters * 3 + 3) // 4

    paragraph_end = text.rfind(
        "\n\n",
        minimum_end,
        hard_end,
    )

    if paragraph_end >= minimum_end:
        return paragraph_end

    for position in range(
        hard_end,
        minimum_end - 1,
        -1,
    ):
        if text[position - 1].isspace():
            return position

    # Long words or other unbroken text.
    return hard_end


def _next_start(
    text: str,
    start: int,
    end: int,
    overlap: int,
) -> int:
    target = end - overlap

    # Prefer starting on a complete word when a suitable
    # boundary exists within the overlap window.
    if (
        overlap
        and target > start
        and not text[target - 1].isspace()
        and not text[target].isspace()
    ):
        for position in range(target, end):
            if text[position].isspace():
                return position + 1

    return target


def _chunk_spans(
    text: str,
    policy: ChunkingPolicy,
) -> Iterator[tuple[int, int]]:
    length = len(text.rstrip())

    start = 0
    previous_end = 0

    while start < length:
        while start < length and text[start].isspace():
            start += 1

        end = _choose_end(
            text,
            start,
            length,
            policy,
        )

        trimmed_end = end

        while trimmed_end > start and text[trimmed_end - 1].isspace():
            trimmed_end -= 1

        # Prevent duplicate chunks that contain only
        # previously emitted overlapping content.
        if trimmed_end > previous_end:
            yield start, trimmed_end
            previous_end = trimmed_end

        if end >= length:
            break

        start = _next_start(
            text,
            start,
            end,
            policy.overlap_characters,
        )


def chunk_document(
    pages: Sequence[ProcessedPage],
    policy: ChunkingPolicy = ChunkingPolicy(),
) -> tuple[DocumentChunk, ...]:
    """Create ordered chunks without crossing page boundaries.

    Offsets are zero-based Python Unicode character offsets.
    The end offset is exclusive.
    """

    _validate_pages(pages)

    chunks: list[DocumentChunk] = []

    for page in pages:
        text = page.normalized_text

        for page_chunk_index, (start, end) in enumerate(
            _chunk_spans(text, policy),
            start=1,
        ):
            if len(chunks) >= MAX_CHUNKS:
                raise ValueError("DOCUMENT_CHUNK_LIMIT_EXCEEDED")

            chunk_text = text[start:end]

            chunks.append(
                DocumentChunk(
                    chunk_index=len(chunks) + 1,
                    page_number=page.page_number,
                    page_chunk_index=page_chunk_index,
                    start_char=start,
                    end_char=end,
                    text=chunk_text,
                    sha256=hashlib.sha256(chunk_text.encode("utf-8")).hexdigest(),
                    text_source=page.text_source,
                    normalization_status=page.normalization_status,
                )
            )

    return tuple(chunks)
