import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO

from app.storage.base import (
    CHUNK_SIZE,
    DEFAULT_MAX_BYTES,
    InvalidStorageKey,
    InvalidStorageSize,
    StorageAlreadyExists,
    StorageError,
    StorageNotFound,
    validate_key,
)


class LocalDocumentStorage:
    def __init__(
        self,
        root: Path,
        max_size_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        if max_size_bytes <= 0:
            raise ValueError("Storage size limit must be positive.")

        self.root = root.expanduser().resolve()
        self.max_size_bytes = max_size_bytes

        try:
            self.root.mkdir(
                parents=True,
                exist_ok=True,
                mode=0o700,
            )

            info = self.root.stat()

            if info.st_uid != os.geteuid():
                raise StorageError("Storage root must belong to the application user.")

            if stat.S_IMODE(info.st_mode) & 0o077:
                raise StorageError("Storage root must have private permissions.")

        except OSError as exc:
            raise StorageError("Unable to initialize local storage.") from exc

    def _path(self, key: str) -> Path:
        validate_key(key)

        candidate = self.root

        for part in key.split("/"):
            candidate = candidate / part

            if candidate.is_symlink():
                raise InvalidStorageKey("Symbolic links are not permitted.")

        if not candidate.resolve().is_relative_to(self.root):
            raise InvalidStorageKey("Path outside storage root.")

        return candidate

    def put(
        self,
        key: str,
        source: BinaryIO,
        *,
        size_bytes: int,
    ) -> None:
        if not 0 < size_bytes <= self.max_size_bytes:
            raise InvalidStorageSize("Document size exceeds permitted limits.")

        path = self._path(key)

        try:
            path.parent.mkdir(
                parents=True,
                exist_ok=True,
                mode=0o700,
            )

            with NamedTemporaryFile(
                mode="w+b",
                dir=path.parent,
                prefix=".upload-",
            ) as temporary:
                remaining = size_bytes

                while remaining:
                    chunk = source.read(min(CHUNK_SIZE, remaining))

                    if not chunk or len(chunk) > remaining:
                        raise InvalidStorageSize("Content length mismatch.")

                    temporary.write(chunk)
                    remaining -= len(chunk)

                if source.read(1):
                    raise InvalidStorageSize("Content exceeds declared size.")

                temporary.flush()
                os.fsync(temporary.fileno())

                os.link(temporary.name, path)

            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)

        except FileExistsError as exc:
            raise StorageAlreadyExists("Document object already exists.") from exc

        except OSError as exc:
            raise StorageError("Unable to store document.") from exc

    @contextmanager
    def open(self, key: str) -> Iterator[BinaryIO]:
        path = self._path(key)

        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(path, flags)

            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise StorageError("Storage object is not a regular file.")
                file = os.fdopen(fd, "rb")
            except BaseException:
                os.close(fd)
                raise

        except FileNotFoundError as exc:
            raise StorageNotFound("Document object not found.") from exc

        except OSError as exc:
            raise StorageError("Unable to open document.") from exc

        with file:
            yield file

    def delete(self, key: str) -> None:
        path = self._path(key)

        try:
            path.unlink(missing_ok=True)

        except OSError as exc:
            raise StorageError("Unable to delete document.") from exc
