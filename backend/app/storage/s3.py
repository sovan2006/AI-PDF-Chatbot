import hashlib
from base64 import b64encode
from collections.abc import Iterator
from contextlib import contextmanager
from tempfile import SpooledTemporaryFile
from typing import BinaryIO

from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError

from app.storage.base import (
    CHUNK_SIZE,
    DEFAULT_MAX_BYTES,
    InvalidStorageSize,
    StorageAlreadyExists,
    StorageError,
    StorageNotFound,
    StorageReader,
    validate_key,
)


class _SafeS3Reader:
    def __init__(self, body) -> None:
        self._body = body

    def read(self, size: int = -1) -> bytes:
        try:
            return self._body.read(size)
        except (BotoCoreError, ClientError) as exc:
            raise StorageError("Unable to read document.") from exc

    def close(self) -> None:
        self._body.close()


class S3DocumentStorage:
    def __init__(
        self,
        client: BaseClient,
        bucket: str,
        max_size_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        if not bucket.strip():
            raise ValueError("Storage bucket is required.")

        if max_size_bytes <= 0:
            raise ValueError("Storage size limit must be positive.")

        self.client = client
        self.bucket = bucket
        self.max_size_bytes = max_size_bytes

    def put(
        self,
        key: str,
        source: BinaryIO,
        *,
        size_bytes: int,
    ) -> None:
        validate_key(key)

        if not 0 < size_bytes <= self.max_size_bytes:
            raise InvalidStorageSize("Document size exceeds permitted limits.")

        digest = hashlib.sha256()

        try:
            with SpooledTemporaryFile(
                max_size=CHUNK_SIZE,
                mode="w+b",
            ) as temporary:
                remaining = size_bytes

                while remaining:
                    chunk = source.read(min(CHUNK_SIZE, remaining))

                    if not chunk or len(chunk) > remaining:
                        raise InvalidStorageSize("Content length mismatch.")

                    temporary.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)

                if source.read(1):
                    raise InvalidStorageSize("Content exceeds declared size.")

                temporary.seek(0)

                self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=temporary,
                    ContentLength=size_bytes,
                    ContentType="application/pdf",
                    ChecksumSHA256=b64encode(digest.digest()).decode("ascii"),
                    IfNoneMatch="*",
                )

        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")

            if code == "PreconditionFailed" or status == 412:
                raise StorageAlreadyExists("Document object already exists.") from exc

            if code == "ConditionalRequestConflict" or status == 409:
                raise StorageError(
                    "Concurrent storage conflict. Reconciliation needed."
                ) from exc

            raise StorageError("Unable to store document.") from exc

        except (BotoCoreError, OSError) as exc:
            raise StorageError("Unable to store document.") from exc

    @contextmanager
    def open(self, key: str) -> Iterator[StorageReader]:
        validate_key(key)

        try:
            response = self.client.get_object(
                Bucket=self.bucket,
                Key=key,
            )

        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")

            if code in {"NoSuchKey", "NotFound", "404"}:
                raise StorageNotFound("Document object not found.") from exc

            raise StorageError("Unable to retrieve document.") from exc

        except BotoCoreError as exc:
            raise StorageError("Unable to retrieve document.") from exc

        body = response["Body"]

        try:
            yield _SafeS3Reader(body)
        finally:
            body.close()

    def delete(self, key: str) -> None:
        validate_key(key)

        try:
            self.client.delete_object(
                Bucket=self.bucket,
                Key=key,
            )

        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")

            if code == "NoSuchKey":
                return

            raise StorageError("Unable to delete document.") from exc

        except BotoCoreError as exc:
            raise StorageError("Unable to delete document.") from exc
