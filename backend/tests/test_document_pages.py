import pytest

from app.documents.extraction import (
    ExtractedPage,
    ExtractionResult,
)
from app.services.document_pages import (
    clean_storage_text,
    prepare_pages,
)


def make_result(*texts: str) -> ExtractionResult:
    return ExtractionResult(
        pages=tuple(
            ExtractedPage(
                page_number=number,
                text=text,
                needs_ocr=not bool(text.strip()),
            )
            for number, text in enumerate(texts, start=1)
        )
    )


def test_prepare_preserves_page_order():
    result = make_result(
        "First page",
        "Second page",
        "Third page",
    )

    pages = prepare_pages(result)

    assert [page[0] for page in pages] == [1, 2, 3]
    assert pages[0][1] == "First page"


def test_blank_pages_require_ocr():
    result = make_result("Text", "", "   ")

    pages = prepare_pages(result)

    assert pages[0][2] is False
    assert pages[1][2] is True
    assert pages[2][2] is True


def test_preserves_multilingual_text():
    text = "English বাংলা हिन्दी"

    assert prepare_pages(make_result(text))[0][1] == text


def test_removes_null_characters():
    assert clean_storage_text("A\x00B") == "AB"


def test_replaces_invalid_surrogates():
    assert clean_storage_text("A\ud800B") == "A\ufffdB"


def test_ocr_flag_after_storage_cleanup():
    pages = prepare_pages(make_result("\x00"))

    assert pages == [(1, "", True)]


def test_empty_extraction_rejected():
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_COUNT",
    ):
        prepare_pages(make_result())


def test_page_count_limit():
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_COUNT",
    ):
        prepare_pages(make_result(*([""] * 501)))


def test_page_text_limit():
    with pytest.raises(
        ValueError,
        match="PAGE_TEXT_LIMIT_EXCEEDED",
    ):
        prepare_pages(make_result("A" * 200_001))


def test_total_text_limit():
    with pytest.raises(
        ValueError,
        match="TOTAL_TEXT_LIMIT_EXCEEDED",
    ):
        prepare_pages(make_result(*(["A" * 200_000] * 11)))


def test_invalid_page_sequence():
    result = ExtractionResult(
        pages=(
            ExtractedPage(
                page_number=2,
                text="Invalid sequence",
                needs_ocr=False,
            ),
        )
    )

    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_SEQUENCE",
    ):
        prepare_pages(result)


def test_page_storage_boundary():
    text = "A" * 200_000

    pages = prepare_pages(make_result(text))

    assert len(pages[0][1]) == 200_000


def test_non_string_page_text_rejected():
    result = ExtractionResult(
        pages=(
            ExtractedPage(
                page_number=1,
                text=None,
                needs_ocr=False,
            ),
        )
    )

    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_TEXT",
    ):
        prepare_pages(result)
