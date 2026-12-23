import pytest

from app.documents.normalization import (
    assess_text_quality,
    normalize_page,
    normalize_pages,
    normalize_text,
)


def test_line_endings():
    source = "One\r\nTwo\rThree\u2028Four\u2029Five"

    assert normalize_text(source) == ("One\nTwo\nThree\nFour\n\nFive")


def test_horizontal_whitespace():
    assert normalize_text("A\tB\u00a0C   ") == "A   B C"


def test_blank_line_normalization():
    source = "\n\nFirst\n \n\n\nSecond\n\n"

    assert normalize_text(source) == "First\n\nSecond"


def test_multilingual_nfc_normalization():
    source = "Cafe\u0301 বাংলা हिन्दी"

    assert normalize_text(source) == "Café বাংলা हिन्दी"


def test_control_character_removal():
    assert normalize_text("A\x00\x01\x7f\x80B") == "AB"


def test_invalid_surrogate_replacement():
    assert normalize_text("A\ud800B") == "A\ufffdB"


def test_unicode_joiners_preserved():
    source = "A\u200dB\u200cC"

    assert normalize_text(source) == source


def test_mathematical_symbols_preserved():
    source = "E = mc²\nhyphen-\nated"

    assert normalize_text(source) == source


def test_normalization_is_idempotent():
    source = "\n Cafe\u0301\tবাংলা\x00   \r\n\r\nText"

    normalized = normalize_text(source)

    assert normalize_text(normalized) == normalized


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", "empty"),
        ("\u200d", "empty"),
        ("বাংলা", "usable"),
        ("∑ ∫", "review"),
        ("AB\ufffd", "review"),
        ("ABCDEFGHIJ\ufffd", "usable"),
    ],
)
def test_text_quality(text, expected):
    page = normalize_page(1, text)

    assert page.quality.status == expected
    assert page.needs_ocr == (expected == "empty")


def test_quality_character_counts():
    quality = assess_text_quality("ABC 123 \ufffd")

    assert quality.visible_characters == 7
    assert quality.alphanumeric_characters == 6
    assert quality.replacement_characters == 1


def test_document_page_sequence():
    pages = normalize_pages(
        [
            (1, "First page"),
            (2, ""),
            (3, "বাংলা हिन्दी"),
        ]
    )

    assert [page.page_number for page in pages] == [1, 2, 3]
    assert pages[0].needs_ocr is False
    assert pages[1].needs_ocr is True
    assert pages[2].text == "বাংলা हिन्दी"


@pytest.mark.parametrize(
    ("pages", "error"),
    [
        ([], "INVALID_PAGE_COUNT"),
        ([(2, "A")], "INVALID_PAGE_SEQUENCE"),
        ([(1, "A"), (1, "B")], "INVALID_PAGE_SEQUENCE"),
        ([(1, "A")] * 501, "INVALID_PAGE_COUNT"),
    ],
)
def test_invalid_document_pages(pages, error):
    with pytest.raises(ValueError, match=error):
        normalize_pages(pages)


@pytest.mark.parametrize("number", [0, 501, True])
def test_invalid_page_number(number):
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_NUMBER",
    ):
        normalize_page(number, "Text")


def test_invalid_raw_text():
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_TEXT",
    ):
        normalize_text(None)


def test_invalid_document_text():
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_TEXT",
    ):
        normalize_pages([(1, None)])


def test_raw_page_text_limit():
    with pytest.raises(
        ValueError,
        match="RAW_PAGE_TEXT_LIMIT_EXCEEDED",
    ):
        normalize_text("A" * 200_001)


def test_normalized_page_text_limit():
    with pytest.raises(
        ValueError,
        match="NORMALIZED_PAGE_TEXT_LIMIT_EXCEEDED",
    ):
        normalize_text("\tX" * 60_000)


def test_raw_document_text_limit():
    pages = [(number, "A" * 200_000) for number in range(1, 12)]

    with pytest.raises(
        ValueError,
        match="RAW_DOCUMENT_TEXT_LIMIT_EXCEEDED",
    ):
        normalize_pages(pages)


def test_normalized_document_text_limit():
    pages = [(number, "\tX" * 40_000) for number in range(1, 14)]

    with pytest.raises(
        ValueError,
        match="NORMALIZED_DOCUMENT_TEXT_LIMIT_EXCEEDED",
    ):
        normalize_pages(pages)
