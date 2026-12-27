import hashlib
from base64 import b64encode
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError
from botocore.response import StreamingBody
from botocore.stub import ANY, Stubber
from pydantic import ValidationError

from app.storage.base import (
    InvalidStorageKey,
    InvalidStorageSize,
    StorageAlreadyExists,
    StorageError,
    StorageNotFound,
    document_storage_key,
)
from app.storage.factory import build_storage
from app.storage.s3 import S3DocumentStorage
from app.storage.settings import StorageSettings

BUCKET = "documind-test-bucket"


@pytest.fixture
def key():
    return document_storage_key(uuid4(), uuid4())


@pytest.fixture
def s3():
    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )

    try:
        with Stubber(client) as stubber:
            yield (
                S3DocumentStorage(
                    client=client,
                    bucket=BUCKET,
                    max_size_bytes=1024,
                ),
                stubber,
            )
            stubber.assert_no_pending_responses()
    finally:
        client.close()


def _expected_put(key, content):
    return {
        "Bucket": BUCKET,
        "Key": key,
        "Body": ANY,
        "ContentLength": len(content),
        "ContentType": "application/pdf",
        "ChecksumSHA256": b64encode(hashlib.sha256(content).digest()).decode("ascii"),
        "IfNoneMatch": "*",
    }


def test_s3_conditional_put(s3, key):
    storage, stubber = s3
    content = b"test document"

    stubber.add_response(
        "put_object",
        {"ETag": '"example-etag"'},
        _expected_put(key, content),
    )

    storage.put(
        key,
        BytesIO(content),
        size_bytes=len(content),
    )


@pytest.mark.parametrize(
    ("code", "status", "exception"),
    [
        ("PreconditionFailed", 412, StorageAlreadyExists),
        ("ConditionalRequestConflict", 409, StorageError),
        ("AccessDenied", 403, StorageError),
    ],
)
def test_s3_put_errors(s3, key, code, status, exception):
    storage, stubber = s3
    content = b"test"

    stubber.add_client_error(
        "put_object",
        service_error_code=code,
        http_status_code=status,
        expected_params=_expected_put(key, content),
    )

    with pytest.raises(exception):
        storage.put(
            key,
            BytesIO(content),
            size_bytes=len(content),
        )


@pytest.mark.parametrize(
    ("content", "declared_size"),
    [
        (b"a", 0),
        (b"abc", 2),
        (b"a", 2),
        (b"a", 1025),
    ],
)
def test_s3_invalid_size(s3, key, content, declared_size):
    storage, _ = s3

    with pytest.raises(InvalidStorageSize):
        storage.put(
            key,
            BytesIO(content),
            size_bytes=declared_size,
        )


def test_s3_invalid_key(s3):
    storage, _ = s3

    with pytest.raises(InvalidStorageKey):
        storage.put(
            "../secret.pdf",
            BytesIO(b"test"),
            size_bytes=4,
        )

    with pytest.raises(InvalidStorageKey):
        with storage.open("../secret.pdf"):
            pass

    with pytest.raises(InvalidStorageKey):
        storage.delete("../secret.pdf")


def test_s3_open(s3, key):
    storage, stubber = s3
    content = b"downloaded document"
    raw = BytesIO(content)

    stubber.add_response(
        "get_object",
        {
            "Body": StreamingBody(raw, len(content)),
            "ContentLength": len(content),
        },
        {"Bucket": BUCKET, "Key": key},
    )

    with storage.open(key) as file:
        assert file.read() == content

    assert raw.closed


@pytest.mark.parametrize(
    ("code", "status", "exception"),
    [
        ("NoSuchKey", 404, StorageNotFound),
        ("AccessDenied", 403, StorageError),
        ("NoSuchBucket", 404, StorageError),
    ],
)
def test_s3_open_errors(s3, key, code, status, exception):
    storage, stubber = s3

    stubber.add_client_error(
        "get_object",
        service_error_code=code,
        http_status_code=status,
        expected_params={"Bucket": BUCKET, "Key": key},
    )

    with pytest.raises(exception) as exc:
        with storage.open(key):
            pass

    assert type(exc.value) is exception


def test_s3_delete_idempotent(s3, key):
    storage, stubber = s3

    for _ in range(2):
        stubber.add_response(
            "delete_object",
            {},
            {"Bucket": BUCKET, "Key": key},
        )

    storage.delete(key)
    storage.delete(key)


def test_s3_delete_error(s3, key):
    storage, stubber = s3

    stubber.add_client_error(
        "delete_object",
        service_error_code="AccessDenied",
        http_status_code=403,
        expected_params={"Bucket": BUCKET, "Key": key},
    )

    with pytest.raises(StorageError):
        storage.delete(key)


def test_s3_connection_error(s3, key, monkeypatch):
    storage, _ = s3

    def fail(**kwargs):
        raise EndpointConnectionError(endpoint_url="https://s3.example.invalid")

    monkeypatch.setattr(storage.client, "put_object", fail)

    with pytest.raises(StorageError):
        storage.put(
            key,
            BytesIO(b"test"),
            size_bytes=4,
        )


def test_s3_factory():
    settings = StorageSettings(
        _env_file=None,
        storage_backend="s3",
        storage_s3_bucket=BUCKET,
        storage_s3_region="us-east-1",
        storage_s3_endpoint_url=("https://s3.example.invalid"),
    )

    with patch("app.storage.factory.boto3.client") as mock_client:
        storage = build_storage(settings)

        assert isinstance(storage, S3DocumentStorage)
        assert storage.bucket == BUCKET

        mock_client.assert_called_once()

        assert mock_client.call_args.kwargs["config"].signature_version == "s3v4"


@pytest.mark.parametrize(
    "overrides",
    [
        {"storage_s3_bucket": None},
        {
            "storage_s3_endpoint_url": "http://s3.example.invalid",
        },
        {
            "storage_s3_endpoint_url": "https://user:password@s3.example.invalid",
        },
    ],
)
def test_s3_invalid_configuration(overrides):
    values = {
        "storage_backend": "s3",
        "storage_s3_bucket": BUCKET,
    }
    values.update(overrides)

    with pytest.raises(ValidationError):
        StorageSettings(
            _env_file=None,
            **values,
        )


def test_s3_stream_read_error_wrapped(s3, key):
    storage, stubber = s3

    class FailingBody:
        def read(self, size=-1):
            raise EndpointConnectionError(endpoint_url="https://s3.example.invalid")

        def close(self):
            pass

    stubber.add_response(
        "get_object",
        {"Body": FailingBody()},
        {"Bucket": BUCKET, "Key": key},
    )

    with storage.open(key) as stream:
        with pytest.raises(StorageError):
            stream.read(16)
