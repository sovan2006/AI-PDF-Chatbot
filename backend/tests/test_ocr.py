import subprocess
import sys
from pathlib import Path

import pytest

from app.documents import ocr
from app.documents.ocr import (
    OCRError,
    OCRSettings,
    recognize_pdf_page,
)

PDF = b"%PDF-1.4\nmock"
PNG = b"\x89PNG\r\n\x1a\npixels"


@pytest.fixture(autouse=True)
def isolate_tessdata_environment(monkeypatch):
    monkeypatch.delenv(
        "DOCUMIND_OCR_TESSDATA_DIR",
        raising=False,
    )


@pytest.fixture
def fake_engines(monkeypatch):
    monkeypatch.setattr(
        ocr.shutil,
        "which",
        lambda name: f"/mock/{name}",
    )

    def install(image=PNG, output=b"DocuMind AI"):
        calls = []

        def run(command, *, timeout, stage, directory):
            calls.append((command, timeout, stage, directory))

            if stage == "OCR_RENDER":
                if image is not None:
                    Path(command[-1] + ".png").write_bytes(image)

            elif output is not None:
                Path(command[2] + ".txt").write_bytes(output)

        monkeypatch.setattr(ocr, "_run_command", run)

        return calls

    return install


def test_ocr_success(
    fake_engines,
    monkeypatch,
    tmp_path,
):
    languages = ("eng", "ben", "hin")

    for language in languages:
        model = tmp_path / f"{language}.traineddata"
        model.write_bytes(b"mock-model")

    monkeypatch.setenv(
        "DOCUMIND_OCR_TESSDATA_DIR",
        str(tmp_path),
    )

    calls = fake_engines(
        output="English বাংলা हिन्दी".encode(),
    )

    result = recognize_pdf_page(
        PDF,
        2,
        OCRSettings(languages=languages),
    )

    assert result.page_number == 2
    assert result.text == "English বাংলা हिन्दी"
    assert result.character_count == len(result.text)
    assert result.languages == languages

    assert len(calls) == 2
    assert "eng+ben+hin" in calls[1][0]
    assert "--tessdata-dir" in calls[1][0]
    assert str(tmp_path.resolve()) in calls[1][0]

    assert calls[0][1] == 20
    assert calls[1][1] == 45

    assert not calls[0][3].exists()


def test_default_language_directory(fake_engines):
    calls = fake_engines()

    recognize_pdf_page(PDF, 1)

    assert "--tessdata-dir" not in calls[1][0]


def test_blank_ocr_result(fake_engines):
    fake_engines(output=b"")

    assert recognize_pdf_page(PDF, 1).text == ""


@pytest.mark.parametrize(
    ("data", "page", "error"),
    [
        (None, 1, "OCR_INVALID_PDF"),
        (b"Invalid", 1, "OCR_INVALID_PDF"),
        (PDF, 0, "OCR_INVALID_PAGE_NUMBER"),
        (PDF, 501, "OCR_INVALID_PAGE_NUMBER"),
        (PDF, True, "OCR_INVALID_PAGE_NUMBER"),
    ],
)
def test_invalid_input(data, page, error):
    with pytest.raises(OCRError, match=error):
        recognize_pdf_page(data, page)


def test_pdf_size_limit(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PDF_BYTES", 4)

    with pytest.raises(
        OCRError,
        match="OCR_FILE_LIMIT_EXCEEDED",
    ):
        recognize_pdf_page(PDF, 1)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"languages": ()},
        {"languages": ("xyz",)},
        {"languages": ("eng", "eng")},
        {"languages": ["eng"]},
        {"max_side_pixels": 500},
        {"max_side_pixels": 4000},
        {"render_timeout_seconds": 0},
        {"ocr_timeout_seconds": 91},
    ],
)
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        OCRSettings(**kwargs)


@pytest.mark.parametrize(
    ("binary", "error"),
    [
        ("pdftoppm", "OCR_RENDERER_UNAVAILABLE"),
        ("tesseract", "OCR_ENGINE_UNAVAILABLE"),
    ],
)
def test_missing_binary(monkeypatch, binary, error):
    monkeypatch.setattr(
        ocr.shutil,
        "which",
        lambda name: None if name == binary else f"/mock/{name}",
    )

    with pytest.raises(OCRError, match=error):
        recognize_pdf_page(PDF, 1)


@pytest.mark.parametrize(
    "case",
    ["missing", "invalid", "oversized"],
)
def test_invalid_render_output(
    fake_engines,
    monkeypatch,
    case,
):
    image = PNG

    if case == "missing":
        image = None

    elif case == "invalid":
        image = b"Invalid image"

    elif case == "oversized":
        monkeypatch.setattr(
            ocr,
            "MAX_RENDERED_IMAGE_BYTES",
            8,
        )

    fake_engines(image=image)

    with pytest.raises(
        OCRError,
        match="OCR_RENDER_OUTPUT_INVALID",
    ):
        recognize_pdf_page(PDF, 1)


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("missing", "OCR_OUTPUT_MISSING"),
        ("encoding", "OCR_INVALID_OUTPUT"),
        ("bytes", "OCR_TEXT_LIMIT_EXCEEDED"),
        ("characters", "OCR_TEXT_LIMIT_EXCEEDED"),
    ],
)
def test_invalid_ocr_output(
    fake_engines,
    monkeypatch,
    case,
    error,
):
    output = b"ABCDE"

    if case == "missing":
        output = None

    elif case == "encoding":
        output = b"\xff"

    elif case == "bytes":
        monkeypatch.setattr(
            ocr,
            "MAX_OCR_OUTPUT_BYTES",
            4,
        )

    elif case == "characters":
        monkeypatch.setattr(
            ocr,
            "MAX_OCR_CHARACTERS",
            4,
        )

    fake_engines(output=output)

    with pytest.raises(OCRError, match=error):
        recognize_pdf_page(PDF, 1)


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        (
            subprocess.TimeoutExpired("test", 1),
            "OCR_RENDER_TIMEOUT",
        ),
        (
            subprocess.CalledProcessError(1, "test"),
            "OCR_RENDER_FAILED",
        ),
        (
            FileNotFoundError(),
            "OCR_RENDER_UNAVAILABLE",
        ),
    ],
)
def test_command_failures(
    monkeypatch,
    tmp_path,
    exception,
    error,
):
    def fail(*args, **kwargs):
        raise exception

    monkeypatch.setattr(ocr.subprocess, "run", fail)

    with pytest.raises(OCRError, match=error):
        ocr._run_command(
            ["/mock/engine"],
            timeout=1,
            stage="OCR_RENDER",
            directory=tmp_path,
        )


def test_command_worker_environment(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv(
        "DOCUMIND_TEST_SECRET",
        "test-only-value",
    )

    script = (
        "import os, resource;"
        "assert 'DOCUMIND_TEST_SECRET' not in os.environ;"
        "assert os.environ['OMP_THREAD_LIMIT'] == '1';"
        "assert resource.getrlimit(resource.RLIMIT_FSIZE)[0]"
        " <= 64 * 1024 * 1024"
    )

    ocr._run_command(
        [sys.executable, "-c", script],
        timeout=10,
        stage="OCR_TEST",
        directory=tmp_path,
    )


def test_invalid_language_directory(
    fake_engines,
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv(
        "DOCUMIND_OCR_TESSDATA_DIR",
        str(tmp_path / "missing"),
    )

    calls = fake_engines()

    with pytest.raises(
        OCRError,
        match="OCR_TESSDATA_DIRECTORY_INVALID",
    ):
        recognize_pdf_page(PDF, 1)

    assert calls == []


def test_missing_language_model(
    fake_engines,
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv(
        "DOCUMIND_OCR_TESSDATA_DIR",
        str(tmp_path),
    )

    calls = fake_engines()

    with pytest.raises(
        OCRError,
        match="OCR_LANGUAGE_MODEL_UNAVAILABLE",
    ):
        recognize_pdf_page(PDF, 1)

    assert calls == []


def test_multilingual_directory_required(fake_engines):
    calls = fake_engines()

    with pytest.raises(
        OCRError,
        match="OCR_TESSDATA_DIRECTORY_REQUIRED",
    ):
        recognize_pdf_page(
            PDF,
            1,
            OCRSettings(languages=("eng", "ben")),
        )

    assert calls == []


def test_temporary_storage_failure(
    fake_engines,
    monkeypatch,
):
    fake_engines()

    def fail(**kwargs):
        raise OSError("Test failure")

    monkeypatch.setattr(ocr, "TemporaryDirectory", fail)

    with pytest.raises(
        OCRError,
        match="OCR_TEMP_STORAGE_FAILED",
    ):
        recognize_pdf_page(PDF, 1)
