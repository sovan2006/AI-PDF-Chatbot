import resource
import sys
from pathlib import Path


def main() -> int:
    resource.setrlimit(
        resource.RLIMIT_CPU,
        (4, 5),
    )

    if sys.platform.startswith("linux"):
        memory_limit = 512 * 1024 * 1024

        resource.setrlimit(
            resource.RLIMIT_AS,
            (memory_limit, memory_limit),
        )

    from pypdf import PdfReader

    path = Path(sys.argv[1])
    max_pages = int(sys.argv[2])

    try:
        with path.open("rb") as stream:
            if not stream.read(5).startswith(b"%PDF-"):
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

    except MemoryError:
        return 6

    except Exception:
        return 2

    print(page_count)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
