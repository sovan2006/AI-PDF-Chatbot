import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import make_chunk
from test_document_chunk_schema import session as session
from test_embedding_queue import claim, enqueue
from test_embedding_schema import add_embedding, profile_values

from app.db.models import (
    DocumentChunkEmbedding,
    EmbeddingJob,
    EmbeddingProfile,
)
from app.embeddings.engine import EmbeddedSegment
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.segmentation import EmbeddingSegment
from app.services import embedding_persistence as persistence
from app.services.ingestion_queue import database_now

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database tests require explicit opt-in.",
)

VECTOR = (1.0,) + (0.0,) * 383
OLD_VECTOR = [0.0, 1.0] + [0.0] * 382


@pytest.fixture
def persistence_source(session, document):
    chunk = make_chunk(document.id)

    spec = replace(
        EMBEDDING_PROFILE,
        model_id=f"test/embedding-{uuid4().hex}",
    )

    profile = EmbeddingProfile(**spec.database_values())

    session.add_all([chunk, profile])
    session.flush()

    source = (chunk, profile)

    enqueue(session, source)
    result = claim(session, source)

    assert result is not None

    return chunk, profile, spec, result


def make_result(text, start, end, index=1):
    value = text[start:end]

    return EmbeddedSegment(
        segment=EmbeddingSegment(
            segment_index=index,
            start_char=start,
            end_char=end,
            text=value,
            sha256=persistence.digest(value),
            token_count=12,
        ),
        vector=VECTOR,
    )


def read_rows(session, result):
    return session.scalars(
        select(DocumentChunkEmbedding)
        .where(
            DocumentChunkEmbedding.document_id == result.document_id,
            DocumentChunkEmbedding.chunk_index == result.chunk_index,
            DocumentChunkEmbedding.profile_id == result.profile_id,
        )
        .order_by(DocumentChunkEmbedding.segment_index)
        .execution_options(populate_existing=True)
    ).all()


def test_load_claimed_chunk(session, persistence_source):
    chunk, _, _, result = persistence_source

    assert (
        persistence.load_claimed_chunk(
            session,
            result,
        )
        == chunk.text
    )


def test_invalid_claim_cannot_load(session, persistence_source):
    _, _, _, result = persistence_source

    invalid = replace(result, lease_token=uuid4())

    assert (
        persistence.load_claimed_chunk(
            session,
            invalid,
        )
        is None
    )


def test_atomic_completion(session, persistence_source):
    chunk, _, spec, result = persistence_source

    middle = len(chunk.text) // 2

    results = [
        make_result(chunk.text, 0, middle),
        make_result(
            chunk.text,
            middle - 1,
            len(chunk.text),
            index=2,
        ),
    ]

    assert persistence.persist_embeddings(
        session,
        result,
        results,
        profile=spec,
    )

    rows = read_rows(session, result)
    job = session.get(EmbeddingJob, result.job_id)

    assert len(rows) == 2
    assert rows[0].segment_index == 1
    assert rows[1].segment_index == 2
    assert rows[0].chunk_sha256 == chunk.sha256
    assert rows[1].end_char == len(chunk.text)
    assert len(rows[0].embedding) == 384

    assert job.status == "succeeded"
    assert job.finished_at is not None
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.last_error_code is None


def test_replacement_is_profile_scoped(session, persistence_source):
    chunk, profile, spec, result = persistence_source

    add_embedding(
        session,
        chunk,
        profile,
        embedding=OLD_VECTOR,
    )

    other = EmbeddingProfile(**profile_values())
    session.add(other)
    session.flush()

    add_embedding(
        session,
        chunk,
        other,
        embedding=OLD_VECTOR,
    )

    values = [make_result(chunk.text, 0, len(chunk.text))]

    assert persistence.persist_embeddings(
        session,
        result,
        values,
        profile=spec,
    )

    rows = read_rows(session, result)

    assert len(rows) == 1
    assert rows[0].embedding[0] == 1.0

    other_row = session.get(
        DocumentChunkEmbedding,
        (
            chunk.document_id,
            chunk.chunk_index,
            other.profile_id,
            1,
        ),
    )

    assert other_row.embedding[1] == 1.0


def test_profile_mismatch(session, persistence_source):
    chunk, _, _, result = persistence_source

    with pytest.raises(ValueError, match="PROFILE_MISMATCH"):
        persistence.persist_embeddings(
            session,
            result,
            [make_result(chunk.text, 0, len(chunk.text))],
        )


def test_profile_metadata_mismatch(session, persistence_source):
    chunk, profile, spec, result = persistence_source

    profile.model_revision = "b" * 40
    session.flush()

    with pytest.raises(ValueError, match="METADATA_MISMATCH"):
        persistence.persist_embeddings(
            session,
            result,
            [make_result(chunk.text, 0, len(chunk.text))],
            profile=spec,
        )


def test_corrupted_source_checksum(session, persistence_source):
    chunk, _, spec, result = persistence_source

    replacement = "X" if chunk.text[0] != "X" else "Y"
    chunk.text = replacement + chunk.text[1:]

    session.flush()

    with pytest.raises(ValueError, match="CHECKSUM_MISMATCH"):
        persistence.persist_embeddings(
            session,
            result,
            [make_result(chunk.text, 0, len(chunk.text))],
            profile=spec,
        )


@pytest.mark.parametrize(
    "condition",
    [
        "empty",
        "too_many",
        "index",
        "gap",
        "truncated",
        "hash",
        "text",
        "token_count",
        "offset",
        "wrong_dimension",
        "nan",
        "nonunit",
        "boolean",
    ],
)
def test_invalid_segments(session, persistence_source, condition):
    chunk, _, spec, result = persistence_source
    text = chunk.text

    item = make_result(text, 0, len(text))
    values = [item]

    if condition == "empty":
        values = []
    elif condition == "too_many":
        values = [item] * 513
    elif condition == "gap":
        middle = len(text) // 2

        values = [
            make_result(text, 0, middle),
            make_result(text, middle + 1, len(text), index=2),
        ]
    elif condition == "truncated":
        values = [make_result(text, 0, len(text) - 1)]
    elif condition == "wrong_dimension":
        values = [replace(item, vector=(1.0,))]
    elif condition == "nan":
        values = [
            replace(
                item,
                vector=(float("nan"),) + (0.0,) * 383,
            )
        ]
    elif condition == "nonunit":
        values = [replace(item, vector=(0.0,) * 384)]
    elif condition == "boolean":
        values = [
            replace(
                item,
                vector=(True,) + (0.0,) * 383,
            )
        ]
    else:
        changes = {
            "index": {"segment_index": 2},
            "hash": {"sha256": "f" * 64},
            "text": {"text": "incorrect"},
            "token_count": {"token_count": 449},
            "offset": {"start_char": -1},
        }

        values = [
            replace(
                item,
                segment=replace(
                    item.segment,
                    **changes[condition],
                ),
            )
        ]

    with pytest.raises(ValueError):
        persistence.persist_embeddings(
            session,
            result,
            values,
            profile=spec,
        )

    assert read_rows(session, result) == []

    job = session.get(EmbeddingJob, result.job_id)
    assert job.status == "running"


@pytest.mark.parametrize("condition", ["expired", "wrong_token"])
def test_invalid_lease_cannot_persist(session, persistence_source, condition):
    chunk, _, spec, result = persistence_source
    job = session.get(EmbeddingJob, result.job_id)

    if condition == "expired":
        job.lease_expires_at = database_now(session) - timedelta(seconds=1)
        session.flush()
    else:
        result = replace(result, lease_token=uuid4())

    assert not persistence.persist_embeddings(
        session,
        result,
        [make_result(chunk.text, 0, len(chunk.text))],
        profile=spec,
    )

    assert read_rows(session, result) == []
    assert job.status == "running"


def test_duplicate_completion(session, persistence_source):
    chunk, _, spec, result = persistence_source
    values = [make_result(chunk.text, 0, len(chunk.text))]

    assert persistence.persist_embeddings(
        session,
        result,
        values,
        profile=spec,
    )

    assert not persistence.persist_embeddings(
        session,
        result,
        values,
        profile=spec,
    )

    assert len(read_rows(session, result)) == 1


def test_invalid_result_preserves_existing(session, persistence_source):
    chunk, profile, spec, result = persistence_source

    add_embedding(
        session,
        chunk,
        profile,
        embedding=OLD_VECTOR,
    )

    with pytest.raises(ValueError):
        persistence.persist_embeddings(
            session,
            result,
            [],
            profile=spec,
        )

    rows = read_rows(session, result)

    assert len(rows) == 1
    assert rows[0].embedding[1] == 1.0


def test_late_lease_loss_rolls_back(session, persistence_source, monkeypatch):
    chunk, profile, spec, result = persistence_source

    add_embedding(
        session,
        chunk,
        profile,
        embedding=OLD_VECTOR,
    )

    original = persistence.active_job
    calls = 0

    def simulated_lease_check(session, result):
        nonlocal calls
        calls += 1

        if calls == 2:
            return None

        return original(session, result)

    monkeypatch.setattr(
        persistence,
        "active_job",
        simulated_lease_check,
    )

    assert not persistence.persist_embeddings(
        session,
        result,
        [make_result(chunk.text, 0, len(chunk.text))],
        profile=spec,
    )

    rows = read_rows(session, result)
    job = session.get(EmbeddingJob, result.job_id)

    assert calls == 2
    assert len(rows) == 1
    assert rows[0].embedding[1] == 1.0
    assert job.status == "running"


def test_outer_transaction_rollback(session, persistence_source):
    chunk, _, spec, result = persistence_source

    with session.begin_nested() as transaction:
        assert persistence.persist_embeddings(
            session,
            result,
            [make_result(chunk.text, 0, len(chunk.text))],
            profile=spec,
        )

        transaction.rollback()

    assert read_rows(session, result) == []

    job = session.get(EmbeddingJob, result.job_id)
    assert job.status == "running"


def test_database_failure_preserves_existing(session, persistence_source, monkeypatch):
    chunk, profile, spec, result = persistence_source

    add_embedding(
        session,
        chunk,
        profile,
        embedding=OLD_VECTOR,
    )

    original = persistence.prepare_embedding_records

    def invalid_records(*args, **kwargs):
        records = original(*args, **kwargs)
        records[0]["token_count"] = 0
        return records

    monkeypatch.setattr(
        persistence,
        "prepare_embedding_records",
        invalid_records,
    )

    with pytest.raises(IntegrityError):
        persistence.persist_embeddings(
            session,
            result,
            [make_result(chunk.text, 0, len(chunk.text))],
            profile=spec,
        )

    rows = read_rows(session, result)
    job = session.get(EmbeddingJob, result.job_id)

    assert len(rows) == 1
    assert rows[0].embedding[1] == 1.0
    assert job.status == "running"
