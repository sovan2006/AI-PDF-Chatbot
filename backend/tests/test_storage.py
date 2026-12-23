from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4

import pytest

from app.storage.base import (
    InvalidStorageKey,
    InvalidStorageSize,
    StorageAlreadyExists,
    StorageError,
    StorageNotFound,
    document_storage_key,
)
from app.storage.factory import build_storage
from app.storage.local import LocalDocumentStorage
from app.storage.settings import StorageSettings


@pytest.fixture
def storage(tmp_path):
    return LocalDocumentStorage(tmp_path / "objects")


@pytest.fixture
def key():
    return document_storage_key(uuid4(), uuid4())


def test_storage_round_trip(storage, key):
    content = b"sample document bytes"

    storage.put(
        key,
        BytesIO(content),
        size_bytes=len(content),
    )

    with storage.open(key) as file:
        assert file.read() == content


def test_storage_delete(storage, key):
    storage.put(key, BytesIO(b"test"), size_bytes=4)

    storage.delete(key)

    with pytest.raises(StorageNotFound):
        with storage.open(key):
            pass


def test_storage_delete_is_idempotent(storage, key):
    storage.delete(key)
    storage.delete(key)


def test_storage_missing_object(storage, key):
    with pytest.raises(StorageNotFound):
        with storage.open(key):
            pass


def test_storage_does_not_overwrite(storage, key):
    storage.put(key, BytesIO(b"original"), size_bytes=8)

    with pytest.raises(StorageAlreadyExists):
        storage.put(key, BytesIO(b"changed"), size_bytes=7)

    with storage.open(key) as file:
        assert file.read() == b"original"


@pytest.mark.parametrize(
    "invalid_key",
    [
        "../secret.pdf",
        "/etc/passwd",
        "workspaces/../../secret.pdf",
        "test.txt",
        "workspaces\\secret.pdf",
        "",
    ],
)
def test_storage_rejects_unsafe_keys(storage, invalid_key):
    with pytest.raises(InvalidStorageKey):
        storage.put(
            invalid_key,
            BytesIO(b"test"),
            size_bytes=4,
        )


@pytest.mark.parametrize("declared_size", [0, -1, 2, 10])
def test_storage_rejects_invalid_size(storage, key, declared_size):
    with pytest.raises(InvalidStorageSize):
        storage.put(
            key,
            BytesIO(b"test"),
            size_bytes=declared_size,
        )

    assert not (storage.root / key).exists()

    assert not list(storage.root.rglob(".upload-*"))


def test_storage_size_limit(tmp_path, key):
    storage = LocalDocumentStorage(
        root=tmp_path / "objects",
        max_size_bytes=4,
    )

    with pytest.raises(InvalidStorageSize):
        storage.put(
            key,
            BytesIO(b"12345"),
            size_bytes=5,
        )


def test_storage_rejects_symlink(storage, tmp_path, key):
    outside = tmp_path / "outside"
    outside.mkdir()

    (storage.root / "workspaces").symlink_to(
        outside,
        target_is_directory=True,
    )

    with pytest.raises(InvalidStorageKey):
        storage.put(
            key,
            BytesIO(b"test"),
            size_bytes=4,
        )

    assert not list(outside.iterdir())


def test_storage_private_permissions(storage, key):
    storage.put(key, BytesIO(b"test"), size_bytes=4)

    assert storage.root.stat().st_mode & 0o077 == 0
    assert (storage.root / key).stat().st_mode & 0o077 == 0


def test_storage_rejects_public_root(tmp_path):
    public_root = tmp_path / "public"
    public_root.mkdir()
    public_root.chmod(0o755)

    with pytest.raises(StorageError):
        LocalDocumentStorage(public_root)


def test_storage_concurrent_writes(storage, key):
    def write(content):
        try:
            storage.put(
                key,
                BytesIO(content),
                size_bytes=len(content),
            )
            return True
        except StorageAlreadyExists:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(write, [b"first", b"second"]))

    assert results.count(True) == 1
    assert results.count(False) == 1

    with storage.open(key) as file:
        assert file.read() in {b"first", b"second"}


def test_storage_factory(tmp_path, key):
    settings = StorageSettings(
        _env_file=None,
        storage_backend="local",
        storage_local_root=tmp_path / "objects",
        storage_max_bytes=1024,
    )

    storage = build_storage(settings)

    storage.put(key, BytesIO(b"test"), size_bytes=4)

    with storage.open(key) as file:
        assert file.read() == b"test"
