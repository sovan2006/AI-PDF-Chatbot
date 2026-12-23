from unittest.mock import Mock

import pytest

from app.documents import ocr_pipeline
from app.documents.ocr import OCRError, OCRResult
from app.documents.ocr_pipeline import (
    OCRPolicy,
    process_document_pages,
)

PDF = b"%PDF-1.4\nmock"


def result_for(page, text="Recognized document text"):
    return OCRResult(
        page_number=page,
        text=text,
        languages=("eng", "ben", "hin"),
    )


def test_native_text_does_not_require_ocr(monkeypatch):
    engine = Mock()

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    pages = process_document_pages(PDF, [(1, "Original digital text")])

    assert pages[0].text_source == "native"
    assert pages[0].ocr_status == "not_required"
    assert not pages[0].needs_ocr
    assert pages[0].ocr_text is None

    engine.assert_not_called()


def test_scanned_page_uses_ocr(monkeypatch):
    engine = Mock(return_value=result_for(1))

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    page = process_document_pages(PDF, [(1, "")])[0]

    assert page.raw_text == ""
    assert page.ocr_text == "Recognized document text"
    assert page.normalized_text == "Recognized document text"
    assert page.text_source == "ocr"
    assert page.ocr_status == "recognized"
    assert page.ocr_languages == ("eng", "ben", "hin")
    assert not page.needs_ocr

    engine.assert_called_once()


def test_mixed_document(monkeypatch):
    engine = Mock(return_value=result_for(2))

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    pages = process_document_pages(
        PDF,
        [
            (1, "Native paragraph"),
            (2, ""),
            (3, "Another digital page"),
        ],
    )

    assert [p.page_number for p in pages] == [1, 2, 3]
    assert [p.text_source for p in pages] == ["native", "ocr", "native"]

    engine.assert_called_once()


def test_review_text_is_preserved(monkeypatch):
    engine = Mock()

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    page = process_document_pages(PDF, [(1, "∑ ∫")])[0]

    assert page.normalization_status == "review"
    assert page.ocr_status == "not_required"

    engine.assert_not_called()


@pytest.mark.parametrize("text", ["", "   ", "\u200d"])
def test_empty_ocr_result(monkeypatch, text):
    engine = Mock(return_value=result_for(1, text))

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    page = process_document_pages(PDF, [(1, "")])[0]

    assert page.ocr_status == "empty"
    assert page.text_source == "native"
    assert page.needs_ocr


def test_ocr_failure_preserves_other_pages(monkeypatch):
    engine = Mock(side_effect=OCRError("OCR_RECOGNITION_TIMEOUT"))

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    pages = process_document_pages(
        PDF,
        [(1, ""), (2, "Valid digital page")],
    )

    assert pages[0].ocr_status == "failed"
    assert pages[0].ocr_error == "OCR_RECOGNITION_TIMEOUT"
    assert pages[0].needs_ocr
    assert pages[1].ocr_status == "not_required"


def test_ocr_page_budget(monkeypatch):
    engine = Mock(return_value=result_for(1))

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    pages = process_document_pages(
        PDF,
        [(1, ""), (2, "")],
        OCRPolicy(max_pages=1),
    )

    assert pages[0].ocr_status == "recognized"
    assert pages[1].ocr_status == "skipped_budget"

    engine.assert_called_once()


def test_ocr_time_budget(monkeypatch):
    engine = Mock()

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    page = process_document_pages(
        PDF,
        [(1, "")],
        OCRPolicy(time_budget_seconds=1),
    )[0]

    assert page.ocr_status == "skipped_budget"

    engine.assert_not_called()


def test_result_page_mismatch(monkeypatch):
    engine = Mock(return_value=result_for(2))

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    page = process_document_pages(PDF, [(1, "")])[0]

    assert page.ocr_status == "failed"
    assert page.ocr_error == "OCR_RESULT_MISMATCH"
    assert page.needs_ocr


def test_ocr_document_text_limit(monkeypatch):
    monkeypatch.setattr(ocr_pipeline, "MAX_DOCUMENT_TEXT", 10)

    engine = Mock(return_value=result_for(1, "Long recognized text"))

    monkeypatch.setattr(ocr_pipeline, "recognize_pdf_page", engine)

    page = process_document_pages(PDF, [(1, "")])[0]

    assert page.ocr_status == "failed"
    assert page.ocr_error == ("OCR_DOCUMENT_TEXT_LIMIT_EXCEEDED")
    assert page.ocr_text is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_pages": 0},
        {"max_pages": 21},
        {"max_pages": True},
        {"time_budget_seconds": 0},
        {"time_budget_seconds": 301},
        {"time_budget_seconds": True},
    ],
)
def test_invalid_policy(kwargs):
    with pytest.raises(ValueError):
        OCRPolicy(**kwargs)
