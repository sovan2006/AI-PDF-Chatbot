import hashlib
import os
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_document_chunk_schema import (
    SAMPLE_TEXT,
    make_chunk,
)
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import session as session

from app.db.models import (
    Document,
    DocumentChunk,
    DocumentChunkEmbedding,
    EmbeddingProfile,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)

UNIT_VECTOR = [1.0] + [0.0] * 383


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def profile_values(**overrides):
    values = {
        "model_id": f"test/embedding-{uuid4().hex}",
        "model_revision": "a" * 40,
        "pipeline_version": 1,
        "dimensions": 384,
        "max_tokens": 512,
    }

    values.update(overrides)

    values.setdefault(
        "profile_id",
        digest(
            f"{values['model_id']}|"
            f"{values['model_revision']}|"
            f"{values['pipeline_version']}"
        ),
    )

    return values


def embedding_values(chunk, profile, **overrides):
    values = {
        "document_id": chunk.document_id,
        "chunk_index": chunk.chunk_index,
        "profile_id": profile.profile_id,
        "segment_index": 1,
        "chunk_sha256": chunk.sha256,
        "segment_sha256": digest(SAMPLE_TEXT),
        "start_char": 0,
        "end_char": len(SAMPLE_TEXT),
        "token_count": 12,
        "embedding": UNIT_VECTOR.copy(),
    }

    values.update(overrides)

    return values


@pytest.fixture
def embedding_source(session, document):
    chunk = make_chunk(document.id)
    profile = EmbeddingProfile(**profile_values())

    session.add_all([chunk, profile])
    session.flush()

    return chunk, profile


def add_embedding(session, chunk, profile, **overrides):
    row = DocumentChunkEmbedding(**embedding_values(chunk, profile, **overrides))

    session.add(row)
    session.flush()

    return row


def count_embeddings(session, document_id):
    return session.scalar(
        select(func.count())
        .select_from(DocumentChunkEmbedding)
        .where(DocumentChunkEmbedding.document_id == document_id)
    )


def assert_constraint(session, statement, expected):
    with pytest.raises(IntegrityError) as error:
        with session.begin_nested():
            session.execute(statement)

    assert error.value.orig.diag.constraint_name == expected


def test_embedding_roundtrip(session, embedding_source):
    chunk, profile = embedding_source

    row = add_embedding(session, chunk, profile)

    assert row.chunk_sha256 == chunk.sha256
    assert row.segment_sha256 == digest(SAMPLE_TEXT)

    dimensions, norm = session.execute(
        select(
            func.public.vector_dims(DocumentChunkEmbedding.embedding),
            func.public.vector_norm(DocumentChunkEmbedding.embedding),
        ).where(DocumentChunkEmbedding.document_id == chunk.document_id)
    ).one()

    assert dimensions == 384
    assert norm == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        (
            "dimensions",
            768,
            "ck_embedding_profiles_valid_dimensions",
        ),
        (
            "max_tokens",
            513,
            "ck_embedding_profiles_valid_max_tokens",
        ),
        (
            "model_id",
            " ",
            "ck_embedding_profiles_valid_model_id",
        ),
        (
            "model_revision",
            "invalid",
            "ck_embedding_profiles_valid_model_revision",
        ),
        (
            "pipeline_version",
            0,
            "ck_embedding_profiles_valid_pipeline_version",
        ),
        (
            "profile_id",
            "x" * 64,
            "ck_embedding_profiles_valid_profile_id",
        ),
    ],
)
def test_invalid_profile(
    session,
    field,
    value,
    constraint,
):
    assert_constraint(
        session,
        insert(EmbeddingProfile).values(**profile_values(**{field: value})),
        constraint,
    )


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        (
            "segment_index",
            0,
            "ck_document_chunk_embeddings_valid_segment_index",
        ),
        (
            "segment_index",
            4001,
            "ck_document_chunk_embeddings_valid_segment_index",
        ),
        (
            "start_char",
            -1,
            "ck_document_chunk_embeddings_valid_segment_offsets",
        ),
        (
            "end_char",
            0,
            "ck_document_chunk_embeddings_valid_segment_offsets",
        ),
        (
            "end_char",
            4001,
            "ck_document_chunk_embeddings_valid_segment_offsets",
        ),
        (
            "token_count",
            0,
            "ck_document_chunk_embeddings_valid_token_count",
        ),
        (
            "token_count",
            513,
            "ck_document_chunk_embeddings_valid_token_count",
        ),
        (
            "segment_sha256",
            "invalid",
            "ck_document_chunk_embeddings_valid_segment_sha256",
        ),
        (
            "chunk_sha256",
            "invalid",
            "ck_document_chunk_embeddings_valid_chunk_sha256",
        ),
        (
            "chunk_sha256",
            "f" * 64,
            "fk_chunk_embeddings_source_chunk",
        ),
        (
            "profile_id",
            "f" * 64,
            "fk_chunk_embeddings_profile",
        ),
        (
            "embedding",
            [0.0] * 384,
            "ck_document_chunk_embeddings_valid_embedding_norm",
        ),
        (
            "embedding",
            [2.0] + [0.0] * 383,
            "ck_document_chunk_embeddings_valid_embedding_norm",
        ),
    ],
)
def test_invalid_embedding(
    session,
    embedding_source,
    field,
    value,
    constraint,
):
    chunk, profile = embedding_source

    values = embedding_values(
        chunk,
        profile,
        **{field: value},
    )

    assert_constraint(
        session,
        insert(DocumentChunkEmbedding).values(**values),
        constraint,
    )


@pytest.mark.parametrize(
    "candidate",
    [
        "[1,0,0]",
        "[NaN," + ",".join(["0"] * 383) + "]",
        "[Infinity," + ",".join(["0"] * 383) + "]",
    ],
)
def test_database_rejects_invalid_vector(
    session,
    embedding_source,
    candidate,
):
    chunk, profile = embedding_source

    add_embedding(session, chunk, profile)

    with pytest.raises(DBAPIError) as error:
        with session.begin_nested():
            session.execute(
                text(
                    """
                    UPDATE documind.document_chunk_embeddings
                    SET embedding = CAST(:candidate AS public.vector)
                    WHERE document_id = :document_id
                    """
                ),
                {
                    "candidate": candidate,
                    "document_id": chunk.document_id,
                },
            )

    assert error.value.orig.sqlstate.startswith("22")


def test_duplicate_embedding(session, embedding_source):
    chunk, profile = embedding_source

    add_embedding(session, chunk, profile)

    assert_constraint(
        session,
        insert(DocumentChunkEmbedding).values(**embedding_values(chunk, profile)),
        "pk_document_chunk_embeddings",
    )


def test_duplicate_profile_configuration(
    session,
    embedding_source,
):
    _, profile = embedding_source

    values = profile_values(
        model_id=profile.model_id,
        model_revision=profile.model_revision,
        pipeline_version=profile.pipeline_version,
        profile_id="f" * 64,
    )

    assert_constraint(
        session,
        insert(EmbeddingProfile).values(**values),
        "uq_embedding_profiles_model_version",
    )


def test_model_version_isolation(
    session,
    embedding_source,
):
    chunk, profile = embedding_source

    second = EmbeddingProfile(
        **profile_values(
            model_id=profile.model_id,
            model_revision="b" * 40,
        )
    )

    session.add(second)
    session.flush()

    add_embedding(session, chunk, profile)
    add_embedding(session, chunk, second)

    assert count_embeddings(session, chunk.document_id) == 2


def test_multiple_segments(session, embedding_source):
    chunk, profile = embedding_source

    add_embedding(session, chunk, profile)

    add_embedding(
        session,
        chunk,
        profile,
        segment_index=2,
        start_char=1,
        segment_sha256=digest(SAMPLE_TEXT[1:]),
    )

    assert count_embeddings(session, chunk.document_id) == 2


def test_chunk_cascade_deletion(
    session,
    embedding_source,
):
    chunk, profile = embedding_source
    document_id = chunk.document_id

    add_embedding(session, chunk, profile)

    session.execute(
        delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
    )

    assert count_embeddings(session, document_id) == 0


def test_document_cascade_deletion(
    session,
    embedding_source,
):
    chunk, profile = embedding_source
    document_id = chunk.document_id

    add_embedding(session, chunk, profile)

    session.execute(delete(Document).where(Document.id == document_id))

    assert count_embeddings(session, document_id) == 0


def test_profile_deletion_restricted(
    session,
    embedding_source,
):
    chunk, profile = embedding_source

    add_embedding(session, chunk, profile)

    assert_constraint(
        session,
        delete(EmbeddingProfile).where(
            EmbeddingProfile.profile_id == profile.profile_id
        ),
        "fk_chunk_embeddings_profile",
    )


def test_source_checksum_update_restricted(
    session,
    embedding_source,
):
    chunk, profile = embedding_source

    add_embedding(session, chunk, profile)

    assert_constraint(
        session,
        update(DocumentChunk)
        .where(
            DocumentChunk.document_id == chunk.document_id,
            DocumentChunk.chunk_index == chunk.chunk_index,
        )
        .values(sha256="f" * 64),
        "fk_chunk_embeddings_source_chunk",
    )
