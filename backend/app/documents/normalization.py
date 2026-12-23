import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

NORMALIZATION_VERSION = 1
MAX_PAGES = 500
MAX_PAGE_CHARACTERS = 200_000
MAX_TOTAL_CHARACTERS = 2_000_000

QualityStatus = Literal["empty", "review", "usable"]

LINE_BREAK_TRANSLATION = str.maketrans(
    {
        "\r": "\n",
        "\v": "\n",
        "\f": "\n",
        "\x85": "\n",
        "\u2028": "\n",
        "\u2029": "\n\n",
    }
)


@dataclass(frozen=True, slots=True)
class TextQuality:
    status: QualityStatus
    visible_characters: int
    alphanumeric_characters: int
    replacement_characters: int


@dataclass(frozen=True, slots=True)
class NormalizedPage:
    page_number: int
    text: str
    quality: TextQuality

    @property
    def needs_ocr(self) -> bool:
        return self.quality.status == "empty"

    @property
    def character_count(self) -> int:
        return len(self.text)


def normalize_text(raw_text: str) -> str:
    """Normalize PDF text without changing stored raw text."""

    if not isinstance(raw_text, str):
        raise ValueError("INVALID_PAGE_TEXT")

    if len(raw_text) > MAX_PAGE_CHARACTERS:
        raise ValueError("RAW_PAGE_TEXT_LIMIT_EXCEEDED")

    text = raw_text.replace("\r\n", "\n")
    text = text.translate(LINE_BREAK_TRANSLATION)

    characters: list[str] = []

    for char in text:
        category = unicodedata.category(char)

        if char in ("\n", "\t"):
            characters.append(char)

        elif category == "Zs":
            characters.append(" ")

        elif category == "Cs":
            characters.append("\ufffd")

        elif category != "Cc":
            characters.append(char)

    lines: list[str] = []

    for raw_line in "".join(characters).split("\n"):
        line = raw_line.expandtabs(4).rstrip(" ")

        if line:
            lines.append(line)

        elif lines and lines[-1] != "":
            lines.append("")

    if lines and lines[-1] == "":
        lines.pop()

    normalized = unicodedata.normalize(
        "NFC",
        "\n".join(lines),
    )

    if len(normalized) > MAX_PAGE_CHARACTERS:
        raise ValueError("NORMALIZED_PAGE_TEXT_LIMIT_EXCEEDED")

    return normalized


def assess_text_quality(text: str) -> TextQuality:
    """Estimate text quality without language detection."""

    visible = sum(
        1
        for char in text
        if not char.isspace() and unicodedata.category(char) not in ("Cf", "Cc", "Cs")
    )

    alphanumeric = sum(1 for char in text if char.isalnum())

    replacements = text.count("\ufffd")

    if visible == 0:
        status: QualityStatus = "empty"

    elif alphanumeric == 0 or replacements * 5 >= visible:
        status = "review"

    else:
        status = "usable"

    return TextQuality(
        status=status,
        visible_characters=visible,
        alphanumeric_characters=alphanumeric,
        replacement_characters=replacements,
    )


def normalize_page(
    page_number: int,
    raw_text: str,
) -> NormalizedPage:

    if type(page_number) is not int or not 1 <= page_number <= MAX_PAGES:
        raise ValueError("INVALID_PAGE_NUMBER")

    text = normalize_text(raw_text)

    return NormalizedPage(
        page_number=page_number,
        text=text,
        quality=assess_text_quality(text),
    )


def normalize_pages(
    pages: Sequence[tuple[int, str]],
) -> tuple[NormalizedPage, ...]:

    if not 1 <= len(pages) <= MAX_PAGES:
        raise ValueError("INVALID_PAGE_COUNT")

    results: list[NormalizedPage] = []

    raw_total = 0
    normalized_total = 0

    for expected_number, page in enumerate(pages, start=1):
        page_number, raw_text = page

        if page_number != expected_number:
            raise ValueError("INVALID_PAGE_SEQUENCE")

        if not isinstance(raw_text, str):
            raise ValueError("INVALID_PAGE_TEXT")

        raw_total += len(raw_text)

        if raw_total > MAX_TOTAL_CHARACTERS:
            raise ValueError("RAW_DOCUMENT_TEXT_LIMIT_EXCEEDED")

        normalized = normalize_page(
            page_number,
            raw_text,
        )

        normalized_total += normalized.character_count

        if normalized_total > MAX_TOTAL_CHARACTERS:
            raise ValueError("NORMALIZED_DOCUMENT_TEXT_LIMIT_EXCEEDED")

        results.append(normalized)

    return tuple(results)
