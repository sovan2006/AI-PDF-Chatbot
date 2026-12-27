import pytest

from app.services.document_processing import (
    resolve_processing_status,
)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"storage_status": "pending"}, "storage_pending"),
        ({"storage_status": "failed"}, "storage_failed"),
        ({"storage_status": "deleting"}, "deleting"),
        (
            {"ingestion_status": "not_queued"},
            "ingestion_not_queued",
        ),
        ({"ingestion_status": "queued"}, "ingestion_queued"),
        ({"ingestion_status": "running"}, "ingesting"),
        ({"ingestion_status": "failed"}, "ingestion_failed"),
        (
            {"chunk_count": 0, "embedded_chunks": 0},
            "no_text",
        ),
        (
            {"embedded_chunks": 2},
            "awaiting_embeddings",
        ),
        (
            {"embedded_chunks": 2, "queued_embeddings": 1},
            "embedding",
        ),
        (
            {"embedded_chunks": 2, "running_embeddings": 1},
            "embedding",
        ),
        (
            {"embedded_chunks": 2, "failed_embeddings": 1},
            "embedding_failed",
        ),
        ({}, "indexed"),
    ],
)
def test_processing_status(overrides, expected):
    values = {
        "storage_status": "stored",
        "ingestion_status": "succeeded",
        "chunk_count": 3,
        "embedded_chunks": 3,
        "queued_embeddings": 0,
        "running_embeddings": 0,
        "failed_embeddings": 0,
    }

    values.update(overrides)

    assert resolve_processing_status(**values) == expected
