import hashlib
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session
from test_retrieval_dense import create_document

from app.db.models import DocumentChunk, DocumentPage
from app.retrieval.sparse import sparse_search

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


def add_sparse_chunk(session, document, index, text):
    now = datetime.now(UTC)

    session.add(
        DocumentPage(
            document_id=document.id,
            page_number=index,
            raw_text=text,
            needs_ocr=False,
            normalized_text=text,
            normalization_status="usable",
            normalization_version=1,
            normalized_at=now,
            text_source="native",
            ocr_status="not_required",
            ocr_processed_at=now,
        )
    )

    session.flush()

    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=index,
        page_number=index,
        page_chunk_index=1,
        start_char=0,
        end_char=len(text),
        text=text,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        text_source="native",
        normalization_status="usable",
        chunking_version=1,
    )

    session.add(chunk)
    session.flush()

    return chunk


@pytest.fixture
def dataset(session):
    document = create_document(session)

    add_sparse_chunk(
        session,
        document,
        1,
        "Machine learning is useful.",
    )

    add_sparse_chunk(
        session,
        document,
        2,
        "Machine learning. Machine learning. Machine learning.",
    )

    add_sparse_chunk(
        session,
        document,
        3,
        "বাংলা ভাষা এবং हिंदी भाषा",
    )

    add_sparse_chunk(
        session,
        document,
        4,
        "Gardening requires healthy plants.",
    )

    return document


def test_keyword_ranking(session, dataset):
    hits = sparse_search(
        session,
        dataset.workspace_id,
        "learning",
    )

    assert [hit.chunk_index for hit in hits] == [2, 1]
    assert hits[0].score > hits[1].score > 0


def test_case_insensitive_search(session, dataset):
    lower = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
    )

    upper = sparse_search(
        session,
        dataset.workspace_id,
        "MACHINE",
    )

    assert lower == upper


@pytest.mark.parametrize(
    "query",
    ["বাংলা", "বাংলা ভাষা", "हिंदी", "हिंदी भाषा"],
)
def test_multilingual_search(session, dataset, query):
    hits = sparse_search(
        session,
        dataset.workspace_id,
        query,
    )

    assert len(hits) == 1
    assert hits[0].chunk_index == 3


def test_multiple_query_terms(session, dataset):
    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine learning",
    )

    assert [hit.chunk_index for hit in hits] == [2, 1]


def test_requires_all_query_terms(session, dataset):
    assert (
        sparse_search(
            session,
            dataset.workspace_id,
            "machine gardening",
        )
        == ()
    )


def test_no_embeddings_required(session, dataset):
    hits = sparse_search(
        session,
        dataset.workspace_id,
        "gardening",
    )

    assert len(hits) == 1
    assert hits[0].chunk_index == 4


def test_citation_metadata(session, dataset):
    hit = sparse_search(
        session,
        dataset.workspace_id,
        "gardening",
    )[0]

    assert hit.document_id == dataset.id
    assert hit.page_number == 4
    assert hit.original_filename == "retrieval-test.pdf"
    assert hit.chunk_start_char == 0
    assert hit.chunk_end_char == len(hit.text)
    assert hit.text_source == "native"


def test_workspace_isolation(session, dataset):
    foreign = create_document(session)

    add_sparse_chunk(
        session,
        foreign,
        1,
        "Machine learning",
    )

    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
    )

    assert len(hits) == 2
    assert all(hit.document_id == dataset.id for hit in hits)


def test_document_filter(session, dataset):
    document = create_document(
        session,
        dataset.workspace_id,
    )

    add_sparse_chunk(
        session,
        document,
        1,
        "Machine learning",
    )

    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
        document_ids=(document.id,),
    )

    assert len(hits) == 1
    assert hits[0].document_id == document.id


def test_foreign_document_filter(session, dataset):
    foreign = create_document(session)

    add_sparse_chunk(session, foreign, 1, "Machine learning")

    assert (
        sparse_search(
            session,
            dataset.workspace_id,
            "machine",
            document_ids=(foreign.id,),
        )
        == ()
    )


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_ineligible_documents(session, dataset, status):
    excluded = create_document(
        session,
        dataset.workspace_id,
        status=status,
    )

    add_sparse_chunk(session, excluded, 1, "Machine learning")

    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
    )

    assert len(hits) == 2
    assert all(hit.document_id != excluded.id for hit in hits)


def test_incomplete_ingestion(session, dataset):
    incomplete = create_document(
        session,
        dataset.workspace_id,
        ingestion_status="queued",
    )

    add_sparse_chunk(session, incomplete, 1, "Machine learning")

    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
    )

    assert len(hits) == 2


def test_deterministic_ties(session, dataset):
    add_sparse_chunk(
        session,
        dataset,
        5,
        "Machine learning is useful.",
    )

    first = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
    )

    second = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
    )

    assert first == second
    assert [hit.chunk_index for hit in first] == [2, 1, 5]


def test_limit(session, dataset):
    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
        limit=1,
    )

    assert len(hits) == 1
    assert hits[0].chunk_index == 2


@pytest.mark.parametrize(
    "query",
    ["nonexistentword", "!!!", "machine | gardening"],
)
def test_no_matching_terms(session, dataset, query):
    assert (
        sparse_search(
            session,
            dataset.workspace_id,
            query,
        )
        == ()
    )


def test_empty_workspace(session):
    assert sparse_search(session, uuid4(), "machine") == ()


@pytest.mark.parametrize(
    "query",
    ["", " ", "\x00", "a" * 4001],
)
def test_invalid_query(session, query):
    with pytest.raises(ValueError):
        sparse_search(session, uuid4(), query)


@pytest.mark.parametrize("limit", [0, 201, True, 1.5])
def test_invalid_limit(session, limit):
    with pytest.raises(
        ValueError,
        match="INVALID_RETRIEVAL_LIMIT",
    ):
        sparse_search(
            session,
            uuid4(),
            "machine",
            limit=limit,
        )


def test_invalid_workspace(session):
    with pytest.raises(ValueError, match="INVALID_WORKSPACE_ID"):
        sparse_search(session, "invalid", "machine")


@pytest.mark.parametrize(
    "document_ids",
    [
        (),
        ("invalid",),
        tuple(uuid4() for _ in range(51)),
    ],
)
def test_invalid_document_filter(session, document_ids):
    with pytest.raises(ValueError, match="INVALID_DOCUMENT_FILTER"):
        sparse_search(
            session,
            uuid4(),
            "machine",
            document_ids=document_ids,
        )


def test_duplicate_document_filter(session):
    document_id = uuid4()

    with pytest.raises(ValueError, match="INVALID_DOCUMENT_FILTER"):
        sparse_search(
            session,
            uuid4(),
            "machine",
            document_ids=(document_id, document_id),
        )
