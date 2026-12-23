import re
from contextlib import AbstractContextManager
from typing import BinaryIO, Protocol
from uuid import UUID

DEFAULT_MAX_BYTES = 25 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024

_UUID_PATTERN = (
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}"
)

_KEY_PATTERN = re.compile(rf"workspaces/{_UUID_PATTERN}/documents/{_UUID_PATTERN}\.pdf")


class StorageError(RuntimeError):
    """Base storage exception."""


class InvalidStorageKey(StorageError):
    """Invalid or unsafe storage key."""


class InvalidStorageSize(StorageError):
    """Invalid size or mismatched content length."""


class StorageNotFound(StorageError):
    """Requested object does not exist."""


class StorageAlreadyExists(StorageError):
    """Object already exists."""


def validate_key(key: str) -> str:
    if not _KEY_PATTERN.fullmatch(key):
        raise InvalidStorageKey("Invalid document storage key.")
    return key


def document_storage_key(
    workspace_id: UUID,
    document_id: UUID,
) -> str:
    return validate_key(f"workspaces/{workspace_id}/documents/{document_id}.pdf")


class StorageReader(Protocol):
    def read(self, size: int = -1) -> bytes: ...


class DocumentStorage(Protocol):
    def put(
        self,
        key: str,
        source: BinaryIO,
        *,
        size_bytes: int,
    ) -> None: ...

    def open(
        self,
        key: str,
    ) -> AbstractContextManager[StorageReader]: ...

    def delete(self, key: str) -> None: ...
