import os
import subprocess
import zlib
from io import BytesIO

import pytest
from pypdf import PdfReader

from app.documents.ocr import (
    OCRSettings,
    recognize_pdf_page,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("DOCUMIND_RUN_OCR_TESTS") != "1",
    reason="Live OCR testing requires system dependencies",
)


def make_pdf(objects):
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []

    for number, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))

        pdf.extend(b"%d 0 obj\n%s\nendobj\n" % (number, obj))

    xref = len(pdf)
    size = len(objects) + 1

    pdf.extend(b"xref\n0 %d\n" % size)
    pdf.extend(b"0000000000 65535 f \n")

    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)

    pdf.extend(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
    )

    return bytes(pdf)


def test_real_scanned_pdf_ocr(tmp_path):
    stream = (
        b"BT /F1 36 Tf 60 680 Td "
        b"(DOCUMIND AI) Tj 0 -60 Td "
        b"(DOCUMENT OCR TEST) Tj 0 -60 Td "
        b"(HELLO WORLD) Tj ET"
    )

    source_pdf = make_pdf(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                b"<< /Type /Page /Parent 2 0 R "
                b"/MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 4 0 R >> >> "
                b"/Contents 5 0 R >>"
            ),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        ]
    )

    source = tmp_path / "source.pdf"
    prefix = tmp_path / "raster"

    source.write_bytes(source_pdf)

    subprocess.run(
        [
            "pdftoppm",
            "-f",
            "1",
            "-l",
            "1",
            "-scale-to",
            "1600",
            "-singlefile",
            str(source),
            str(prefix),
        ],
        check=True,
        timeout=20,
    )

    magic, dimensions, depth, pixels = (
        prefix.with_suffix(".ppm").read_bytes().split(b"\n", 3)
    )

    width, height = map(int, dimensions.split())

    assert magic == b"P6"
    assert depth == b"255"
    assert len(pixels) == width * height * 3

    image = zlib.compress(pixels)

    draw = b"q 612 0 0 792 0 0 cm /Scan Do Q"

    scanned_pdf = make_pdf(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                b"<< /Type /Page /Parent 2 0 R "
                b"/MediaBox [0 0 612 792] "
                b"/Resources << /XObject << /Scan 4 0 R >> >> "
                b"/Contents 5 0 R >>"
            ),
            (
                b"<< /Type /XObject /Subtype /Image "
                b"/Width %d /Height %d "
                b"/ColorSpace /DeviceRGB /BitsPerComponent 8 "
                b"/Filter /FlateDecode /Length %d >>\n"
                b"stream\n%s\nendstream" % (width, height, len(image), image)
            ),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(draw), draw),
        ]
    )

    reader = PdfReader(BytesIO(scanned_pdf))

    assert not reader.pages[0].extract_text().strip()

    result = recognize_pdf_page(
        scanned_pdf,
        1,
        OCRSettings(
            languages=("eng", "ben", "hin"),
        ),
    )

    assert result.page_number == 1
    assert "DOCUMIND" in result.text.upper()
    assert "HELLO WORLD" in result.text.upper()

    print("Image-only PDF verification: PASSED")
    print("Recognized text:", result.text)
    print("REAL OCR SMOKE TEST: PASSED")
