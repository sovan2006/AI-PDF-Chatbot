import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError

from app.core.config import BACKEND_DIR
from app.storage.base import DocumentStorage, StorageError
from app.storage.local import LocalDocumentStorage
from app.storage.s3 import S3DocumentStorage
from app.storage.settings import StorageSettings


def build_storage(
    settings: StorageSettings,
) -> DocumentStorage:
    if settings.storage_backend == "local":
        root = settings.storage_local_root

        if not root.is_absolute():
            root = BACKEND_DIR / root

        return LocalDocumentStorage(
            root=root,
            max_size_bytes=settings.storage_max_bytes,
        )

    bucket = settings.storage_s3_bucket

    if not bucket:
        raise StorageError("S3 storage bucket is not configured.")

    try:
        client = boto3.client(
            "s3",
            region_name=settings.storage_s3_region,
            endpoint_url=settings.storage_s3_endpoint_url,
            config=Config(
                signature_version="s3v4",
                connect_timeout=5,
                read_timeout=30,
                retries={
                    "mode": "standard",
                    "total_max_attempts": 3,
                },
                s3={
                    "addressing_style": settings.storage_s3_addressing_style,
                },
            ),
        )

    except BotoCoreError as exc:
        raise StorageError("Unable to initialize S3 storage.") from exc

    return S3DocumentStorage(
        client=client,
        bucket=bucket,
        max_size_bytes=settings.storage_max_bytes,
    )
