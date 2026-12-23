import hashlib
import random
from dataclasses import replace

import pytest

from app.documents import chunking
from app.documents.chunking import (
    CHUNKING_VERSION,
    ChunkingPolicy,
    chunk_document,
)
from app.documents.ocr_pipeline import ProcessedPage


def make_page(
    text="DocuMind AI document processing.",
    *,
    page_number=1,
    status="usable",
    source="native",
    ocr_status="not_required",
):
    return ProcessedPage(
        page_number=page_number,
        raw_text=text,
        normalized_text=text,
        normalization_status=status,
        text_source=source,
        ocr_status=ocr_status,
    )


def assert_chunk_coverage(text, chunks, policy):
    previous_end = 0

    for chunk in chunks:
        assert 0 < chunk.character_count <= policy.max_characters

        assert chunk.text == text[chunk.start_char : chunk.end_char]

        assert chunk.text == chunk.text.strip()

        assert chunk.sha256 == hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()

        assert chunk.end_char > previous_end

        assert chunk.start_char >= previous_end - policy.overlap_characters

        if chunk.start_char > previous_end:
            assert not text[previous_end : chunk.start_char].strip()

        previous_end = chunk.end_char

    assert not text[previous_end:].strip()


def test_default_policy():
    policy = ChunkingPolicy()

    assert policy.max_characters == 1000
    assert policy.overlap_characters == 150


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_characters": 255},
        {"max_characters": 4001},
        {"max_characters": True},
        {"max_characters": 1000.0},
        {"overlap_characters": -1},
        {"overlap_characters": 251},
        {"overlap_characters": False},
        {"overlap_characters": 150.0},
    ],
)
def test_invalid_policy(kwargs):
    with pytest.raises(ValueError):
        ChunkingPolicy(**kwargs)


def test_short_document():
    page = make_page()

    chunks = chunk_document([page])

    assert len(chunks) == 1

    chunk = chunks[0]

    assert chunk.chunk_index == 1
    assert chunk.page_number == 1
    assert chunk.page_chunk_index == 1

    assert chunk.start_char == 0
    assert chunk.end_char == len(page.normalized_text)

    assert chunk.text == page.normalized_text
    assert chunk.text_source == "native"
    assert chunk.chunking_version == CHUNKING_VERSION

    assert_chunk_coverage(
        page.normalized_text,
        chunks,
        ChunkingPolicy(),
    )


def test_page_order_and_provenance():
    pages = [
        make_page("Native document content."),
        make_page(
            "OCR recognized document content.",
            page_number=2,
            source="ocr",
            ocr_status="recognized",
        ),
        make_page(
            "Mathematical content: ∑ ∫ ∞",
            page_number=3,
            status="review",
        ),
    ]

    chunks = chunk_document(pages)

    assert [c.chunk_index for c in chunks] == [1, 2, 3]
    assert [c.page_number for c in chunks] == [1, 2, 3]

    assert [c.page_chunk_index for c in chunks] == [1, 1, 1]

    assert chunks[1].text_source == "ocr"
    assert chunks[2].normalization_status == "review"


def test_multiple_chunks_per_page():
    policy = ChunkingPolicy(
        max_characters=256,
        overlap_characters=64,
    )

    pages = [
        make_page("A" * 600),
        make_page(
            "B" * 500,
            page_number=2,
        ),
    ]

    chunks = chunk_document(pages, policy)

    assert [c.chunk_index for c in chunks] == list(range(1, len(chunks) + 1))

    for page in pages:
        page_chunks = [
            chunk for chunk in chunks if chunk.page_number == page.page_number
        ]

        assert [c.page_chunk_index for c in page_chunks] == list(
            range(1, len(page_chunks) + 1)
        )

        assert_chunk_coverage(
            page.normalized_text,
            page_chunks,
            policy,
        )


def test_paragraph_boundary_preferred():
    text = "A" * 200 + "\n\n" + "B" * 200

    policy = ChunkingPolicy(
        max_characters=256,
        overlap_characters=64,
    )

    chunks = chunk_document(
        [make_page(text)],
        policy,
    )

    assert chunks[0].end_char == 200
    assert chunks[0].text == "A" * 200

    assert_chunk_coverage(text, chunks, policy)


def test_word_boundary_preferred():
    text = "word " * 150

    policy = ChunkingPolicy(
        max_characters=256,
        overlap_characters=64,
    )

    chunks = chunk_document(
        [make_page(text)],
        policy,
    )

    for chunk in chunks:
        assert chunk.text.startswith("word")
        assert chunk.text.endswith("word")

    assert_chunk_coverage(text, chunks, policy)


@pytest.mark.parametrize(
    "overlap",
    [0, 64],
)
def test_hard_boundary_and_overlap(overlap):
    text = "A" * 800

    policy = ChunkingPolicy(
        max_characters=256,
        overlap_characters=overlap,
    )

    chunks = chunk_document(
        [make_page(text)],
        policy,
    )

    assert len(chunks) == 4

    assert chunks[0].start_char == 0
    assert chunks[0].end_char == 256

    assert chunks[1].start_char == 256 - overlap

    assert_chunk_coverage(text, chunks, policy)


@pytest.mark.parametrize(
    "text",
    [
        "Machine learning and retrieval augmented generation. " * 80,
        "বাংলা ভাষায় কৃত্রিম বুদ্ধিমত্তা এবং তথ্য অনুসন্ধান। " * 80,
        "हिंदी भाषा में कृत्रिम बुद्धिमत्ता और सूचना खोज। " * 80,
        "AI বাংলা हिंदी ∑ ∫ √∞ → 你好 " * 80,
        "Sentence one.\n\nSentence two.\n\n" * 100,
    ],
)
def test_multilingual_exact_offsets(text):
    policy = ChunkingPolicy(
        max_characters=256,
        overlap_characters=64,
    )

    chunks = chunk_document(
        [make_page(text)],
        policy,
    )

    assert len(chunks) > 1

    assert_chunk_coverage(text, chunks, policy)


def test_chunking_is_deterministic():
    pages = [make_page("DocuMind AI retrieval system. " * 100)]

    first = chunk_document(pages)
    second = chunk_document(pages)

    assert first == second


def test_large_whitespace_regions():
    text = "A" * 220 + " " * 2000 + "B" * 300 + "\n\n" * 100

    policy = ChunkingPolicy(
        max_characters=256,
        overlap_characters=64,
    )

    chunks = chunk_document(
        [make_page(text)],
        policy,
    )

    assert_chunk_coverage(text, chunks, policy)


def test_randomized_boundary_invariants():
    generator = random.Random(42)

    for _ in range(100):
        text = "".join(
            generator.choice(
                [
                    "A" * generator.randint(1, 1200),
                    " " * generator.randint(1, 1200),
                    "বাংলা ",
                    "हिंदी ",
                    "\n\n",
                    "DocuMind ",
                ]
            )
            for _ in range(20)
        )

        if not text.strip():
            continue

        size = generator.randint(256, 1000)

        policy = ChunkingPolicy(
            max_characters=size,
            overlap_characters=generator.randint(
                0,
                size // 4,
            ),
        )

        chunks = chunk_document(
            [make_page(text)],
            policy,
        )

        assert_chunk_coverage(text, chunks, policy)


@pytest.mark.parametrize(
    "pages",
    [
        [],
        [make_page()] * 501,
    ],
)
def test_invalid_page_count(pages):
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_COUNT",
    ):
        chunk_document(pages)


@pytest.mark.parametrize(
    "pages",
    [
        [make_page(page_number=2)],
        [make_page(page_number=True)],
        [
            make_page(),
            make_page(page_number=3),
        ],
    ],
)
def test_invalid_page_sequence(pages):
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_SEQUENCE",
    ):
        chunk_document(pages)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "   ",
        "invalid\x00text",
        "invalid\ud800text",
    ],
)
def test_invalid_page_text(text):
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_TEXT",
    ):
        chunk_document([make_page(text)])


def test_page_character_limit():
    page = make_page("A" * 200_001)

    with pytest.raises(
        ValueError,
        match="PAGE_TEXT_LIMIT_EXCEEDED",
    ):
        chunk_document([page])


def test_document_character_limit():
    pages = [
        make_page(
            "A" * 200_000,
            page_number=index,
        )
        for index in range(1, 12)
    ]

    with pytest.raises(
        ValueError,
        match="TOTAL_TEXT_LIMIT_EXCEEDED",
    ):
        chunk_document(pages)


@pytest.mark.parametrize(
    ("source", "ocr_status"),
    [
        ("native", "failed"),
        ("native", "recognized"),
        ("ocr", "not_required"),
        ("ocr", "empty"),
        ("ocr", "skipped_budget"),
    ],
)
def test_invalid_page_provenance(
    source,
    ocr_status,
):
    page = make_page(
        source=source,
        ocr_status=ocr_status,
    )

    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_PROVENANCE",
    ):
        chunk_document([page])


@pytest.mark.parametrize(
    "status",
    ["empty", "unknown"],
)
def test_page_not_ready(status):
    page = replace(
        make_page(),
        normalization_status=status,
    )

    with pytest.raises(
        ValueError,
        match="PAGE_NOT_READY_FOR_CHUNKING",
    ):
        chunk_document([page])


def test_document_chunk_count_limit(monkeypatch):
    monkeypatch.setattr(
        chunking,
        "MAX_CHUNKS",
        1,
    )

    policy = ChunkingPolicy(
        max_characters=256,
        overlap_characters=64,
    )

    with pytest.raises(
        ValueError,
        match="DOCUMENT_CHUNK_LIMIT_EXCEEDED",
    ):
        chunk_document(
            [make_page("A" * 1000)],
            policy,
        )
