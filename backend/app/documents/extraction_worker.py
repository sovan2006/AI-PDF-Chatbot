import json
import resource
import sys
from pathlib import Path

MAX_OUTPUT_BYTES = 32 * 1024 * 1024


def configure_resource_limits(cpu_seconds: int = 35) -> None:
    soft = max(20, min(cpu_seconds, 120))
    hard = soft + 5

    resource.setrlimit(
        resource.RLIMIT_CPU,
        (soft, hard),
    )

    resource.setrlimit(
        resource.RLIMIT_FSIZE,
        (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES),
    )

    if sys.platform.startswith("linux"):
        memory_limit = 768 * 1024 * 1024

        resource.setrlimit(
            resource.RLIMIT_AS,
            (memory_limit, memory_limit),
        )


def main() -> int:
    timeout_seconds = int(sys.argv[6]) if len(sys.argv) > 6 else 30
    configure_resource_limits(cpu_seconds=timeout_seconds + 5)

    from pypdf import PdfReader

    input_path = Path(sys.argv[1])
    output_path = Path(sys.argv[2])

    max_pages = int(sys.argv[3])
    max_page_chars = int(sys.argv[4])
    max_total_chars = int(sys.argv[5])

    pages: list[str] = []
    total_chars = 0

    try:
        with input_path.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                return 2

            stream.seek(0)

            reader = PdfReader(
                stream,
                strict=True,
                root_object_recovery_limit=1000,
                xref_stream_maximum_entries=100000,
            )

            if reader.is_encrypted:
                return 3

            page_count = len(reader.pages)

            if not 1 <= page_count <= max_pages:
                return 4

            for page in reader.pages:
                text = page.extract_text() or ""

                if len(text) > max_page_chars:
                    return 5

                total_chars += len(text)

                if total_chars > max_total_chars:
                    return 5

                pages.append(text)

    except MemoryError:
        return 6

    except Exception:
        return 2

    try:
        with output_path.open(
            "x",
            encoding="utf-8",
        ) as output:
            json.dump(
                pages,
                output,
                ensure_ascii=True,
                separators=(",", ":"),
            )

    except MemoryError:
        return 6

    except OSError:
        return 7

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
