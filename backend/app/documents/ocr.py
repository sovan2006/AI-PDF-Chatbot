import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_PAGES = 500
MAX_RENDERED_IMAGE_BYTES = 32 * 1024 * 1024
MAX_OCR_OUTPUT_BYTES = 800_000
MAX_OCR_CHARACTERS = 200_000

SUPPORTED_LANGUAGES = ("eng", "ben", "hin")

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

COMMAND_WORKER = Path(__file__).with_name("ocr_command_worker.py")


class OCRError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class OCRSettings:
    languages: tuple[str, ...] = ("eng",)
    max_side_pixels: int = 2400
    render_timeout_seconds: int = 20
    ocr_timeout_seconds: int = 45
    max_pdf_bytes: int | None = None

    def __post_init__(self):
        if (
            not isinstance(self.languages, tuple)
            or not self.languages
            or any(language not in SUPPORTED_LANGUAGES for language in self.languages)
            or len(set(self.languages)) != len(self.languages)
        ):
            raise ValueError("INVALID_OCR_LANGUAGES")

        if (
            type(self.max_side_pixels) is not int
            or not 1000 <= self.max_side_pixels <= 3200
        ):
            raise ValueError("INVALID_OCR_IMAGE_LIMIT")

        if self.max_pdf_bytes is not None and (
            type(self.max_pdf_bytes) is not int
            or not 1 <= self.max_pdf_bytes <= 100 * 1024 * 1024
        ):
            raise ValueError("INVALID_OCR_FILE_LIMIT")

        for timeout in (
            self.render_timeout_seconds,
            self.ocr_timeout_seconds,
        ):
            if type(timeout) is not int or not 1 <= timeout <= 90:
                raise ValueError("INVALID_OCR_TIMEOUT")


@dataclass(frozen=True, slots=True)
class OCRResult:
    page_number: int
    text: str
    languages: tuple[str, ...]

    @property
    def character_count(self) -> int:
        return len(self.text)


def _language_args(settings: OCRSettings) -> list[str]:
    configured_dir = os.environ.get("DOCUMIND_OCR_TESSDATA_DIR")

    if not configured_dir:
        if settings.languages != ("eng",):
            raise OCRError("OCR_TESSDATA_DIRECTORY_REQUIRED")

        return []

    directory = Path(configured_dir).expanduser().resolve()

    if not directory.is_dir():
        raise OCRError("OCR_TESSDATA_DIRECTORY_INVALID")

    for language in settings.languages:
        model = directory / f"{language}.traineddata"

        if not model.is_file():
            raise OCRError("OCR_LANGUAGE_MODEL_UNAVAILABLE")

    return ["--tessdata-dir", str(directory)]


def _run_command(
    command: list[str],
    *,
    timeout: int,
    stage: str,
    directory: Path,
) -> None:

    environment = {
        "PATH": os.defpath,
        "HOME": str(directory),
        "TMPDIR": str(directory),
        "XDG_CACHE_HOME": str(directory),
        "OMP_THREAD_LIMIT": "1",
    }

    args = [
        sys.executable,
        "-I",
        str(COMMAND_WORKER.resolve()),
        str(timeout),
        *command,
    ]

    try:
        subprocess.run(
            args,
            check=True,
            timeout=timeout,
            cwd=directory,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    except subprocess.TimeoutExpired:
        raise OCRError(f"{stage}_TIMEOUT") from None

    except subprocess.CalledProcessError:
        raise OCRError(f"{stage}_FAILED") from None

    except OSError:
        raise OCRError(f"{stage}_UNAVAILABLE") from None


def _validate_image(path: Path) -> None:
    try:
        size = path.stat().st_size

        with path.open("rb") as stream:
            signature = stream.read(len(PNG_SIGNATURE))

    except OSError:
        raise OCRError("OCR_RENDER_OUTPUT_INVALID") from None

    if (
        signature != PNG_SIGNATURE
        or not len(PNG_SIGNATURE) < size <= MAX_RENDERED_IMAGE_BYTES
    ):
        raise OCRError("OCR_RENDER_OUTPUT_INVALID")


def _read_ocr_text(path: Path) -> str:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_OCR_OUTPUT_BYTES + 1)

    except OSError:
        raise OCRError("OCR_OUTPUT_MISSING") from None

    if len(data) > MAX_OCR_OUTPUT_BYTES:
        raise OCRError("OCR_TEXT_LIMIT_EXCEEDED")

    try:
        text = data.decode("utf-8")

    except UnicodeDecodeError:
        raise OCRError("OCR_INVALID_OUTPUT") from None

    if len(text) > MAX_OCR_CHARACTERS:
        raise OCRError("OCR_TEXT_LIMIT_EXCEEDED")

    return text


def recognize_pdf_page(
    pdf_bytes: bytes,
    page_number: int,
    settings: OCRSettings = OCRSettings(),
) -> OCRResult:
    """Render and recognize one PDF page."""

    if not isinstance(pdf_bytes, bytes) or not pdf_bytes.startswith(b"%PDF-"):
        raise OCRError("OCR_INVALID_PDF")

    max_pdf_bytes = (
        MAX_PDF_BYTES if settings.max_pdf_bytes is None else settings.max_pdf_bytes
    )

    if len(pdf_bytes) > max_pdf_bytes:
        raise OCRError("OCR_FILE_LIMIT_EXCEEDED")

    if type(page_number) is not int or not 1 <= page_number <= MAX_PAGES:
        raise OCRError("OCR_INVALID_PAGE_NUMBER")

    renderer = shutil.which("pdftoppm")
    engine = shutil.which("tesseract")

    if renderer is None:
        raise OCRError("OCR_RENDERER_UNAVAILABLE")

    if engine is None:
        raise OCRError("OCR_ENGINE_UNAVAILABLE")

    tessdata_args = _language_args(settings)

    try:
        with TemporaryDirectory(
            prefix="documind-ocr-",
        ) as temporary:
            directory = Path(temporary).resolve()

            source = directory / "source.pdf"
            image_prefix = directory / "page"
            output_prefix = directory / "recognized"

            source.write_bytes(pdf_bytes)

            _run_command(
                [
                    str(Path(renderer).resolve()),
                    "-f",
                    str(page_number),
                    "-l",
                    str(page_number),
                    "-scale-to",
                    str(settings.max_side_pixels),
                    "-singlefile",
                    "-png",
                    str(source),
                    str(image_prefix),
                ],
                timeout=settings.render_timeout_seconds,
                stage="OCR_RENDER",
                directory=directory,
            )

            image = image_prefix.with_suffix(".png")

            _validate_image(image)

            _run_command(
                [
                    str(Path(engine).resolve()),
                    str(image),
                    str(output_prefix),
                    "-l",
                    "+".join(settings.languages),
                    "--psm",
                    "3",
                    "--oem",
                    "1",
                    *tessdata_args,
                ],
                timeout=settings.ocr_timeout_seconds,
                stage="OCR_RECOGNITION",
                directory=directory,
            )

            text = _read_ocr_text(
                output_prefix.with_suffix(".txt"),
            )

            return OCRResult(
                page_number=page_number,
                text=text,
                languages=settings.languages,
            )

    except OSError:
        raise OCRError("OCR_TEMP_STORAGE_FAILED") from None
