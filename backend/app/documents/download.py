import re
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from tempfile import TemporaryFile
from typing import BinaryIO
from urllib.parse import quote

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.storage.base import DocumentStorage

CHUNK_SIZE = 64 * 1024


class DownloadIntegrityError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class DownloadTicket:
    storage_key: str
    filename: str
    size_bytes: int
    sha256: str


def verify_document(
    storage: DocumentStorage,
    ticket: DownloadTicket,
    *,
    max_size_bytes: int,
) -> BinaryIO:
    if not 0 < ticket.size_bytes <= max_size_bytes:
        raise DownloadIntegrityError("Invalid document size.")

    staged = TemporaryFile(mode="w+b")

    digest = sha256()
    total_bytes = 0

    try:
        with storage.open(ticket.storage_key) as source:
            while True:
                remaining = ticket.size_bytes - total_bytes

                chunk = source.read(min(CHUNK_SIZE, remaining + 1))

                if not chunk:
                    break

                total_bytes += len(chunk)

                if total_bytes > ticket.size_bytes:
                    raise DownloadIntegrityError(
                        "Document size exceeds recorded metadata."
                    )

                digest.update(chunk)
                staged.write(chunk)

        if total_bytes != ticket.size_bytes:
            raise DownloadIntegrityError(
                "Document size does not match recorded metadata."
            )

        if digest.hexdigest() != ticket.sha256:
            raise DownloadIntegrityError("Document checksum verification failed.")

        staged.seek(0)

        return staged

    except BaseException:
        staged.close()
        raise


def attachment_header(filename: str) -> str:
    fallback = "document.pdf"

    if re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]*\.pdf",
        filename,
        flags=re.IGNORECASE,
    ):
        fallback = filename

    encoded = quote(filename, safe="")

    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


class VerifiedPDFResponse(StreamingResponse):
    def __init__(
        self,
        stream: BinaryIO,
        ticket: DownloadTicket,
        release: Callable[[], None],
    ):
        self._stream = stream
        self._release = release

        super().__init__(
            self._chunks(),
            media_type="application/pdf",
            headers={
                "Content-Disposition": attachment_header(ticket.filename),
                "Content-Length": str(ticket.size_bytes),
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Accept-Ranges": "none",
            },
        )

    def _chunks(self):
        while chunk := self._stream.read(CHUNK_SIZE):
            yield chunk

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        try:
            await super().__call__(scope, receive, send)

        finally:
            try:
                self._stream.close()

            finally:
                self._release()
