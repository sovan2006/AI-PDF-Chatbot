import os
from uuid import uuid4

import pytest
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session
from test_retrieval_dense import create_document
from test_retrieval_sparse import add_sparse_chunk
from test_retrieval_sparse import dataset as dataset

from app.retrieval.sparse import sparse_search

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


def test_strict_mode_preserved(session, dataset):
    assert (
        sparse_search(
            session,
            dataset.workspace_id,
            "machine gardening",
        )
        == ()
    )


def test_filtered_or_mode(session, dataset):
    hits = sparse_search(
        session,
        dataset.workspace_id,
        "How can machine or gardening",
        match_mode="filtered_or",
    )

    assert {hit.chunk_index for hit in hits} == {1, 2, 4}


@pytest.mark.parametrize(
    "query",
    [
        "কীভাবে বাংলা ভাষা",
        "हिंदी भाषा कैसे",
    ],
)
def test_multilingual_filtered_or(session, dataset, query):
    hits = sparse_search(
        session,
        dataset.workspace_id,
        query,
        match_mode="filtered_or",
    )

    assert hits
    assert hits[0].chunk_index == 3


@pytest.mark.parametrize(
    "query",
    [
        "how is the",
        "কীভাবে কী হয়",
        "कैसे क्या है",
        "!!!",
    ],
)
def test_no_meaningful_terms(session, dataset, query):
    assert (
        sparse_search(
            session,
            dataset.workspace_id,
            query,
            match_mode="filtered_or",
        )
        == ()
    )


def test_duplicate_terms(session, dataset):
    first = sparse_search(
        session,
        dataset.workspace_id,
        "machine",
        match_mode="filtered_or",
    )

    second = sparse_search(
        session,
        dataset.workspace_id,
        "machine machine machine",
        match_mode="filtered_or",
    )

    assert first == second


def test_lexical_term_limit(session, dataset, caplog):
    kept_query = "machine " + " ".join(f"term{index:03d}" for index in range(65))

    kept_hits = sparse_search(
        session,
        dataset.workspace_id,
        kept_query,
        match_mode="filtered_or",
    )

    assert kept_hits
    assert any(
        "sparse_lexical_terms_truncated" in record.message for record in caplog.records
    )

    # Lexemes are sorted by PostgreSQL tsvector, so terms past index 63 are dropped.
    caplog.clear()
    dropped_query = " ".join(f"aaa{index:03d}" for index in range(64)) + " machine"
    assert (
        sparse_search(
            session,
            dataset.workspace_id,
            dropped_query,
            match_mode="filtered_or",
        )
        == ()
    )
    assert any(
        "sparse_lexical_terms_truncated" in record.message for record in caplog.records
    )


@pytest.mark.parametrize(
    "mode",
    ["invalid", "", True, None],
)
def test_invalid_match_mode(session, mode):
    with pytest.raises(
        ValueError,
        match="INVALID_SPARSE_MATCH_MODE",
    ):
        sparse_search(
            session,
            uuid4(),
            "machine",
            match_mode=mode,
        )


def test_filtered_workspace_isolation(session, dataset):
    foreign = create_document(session)

    add_sparse_chunk(
        session,
        foreign,
        1,
        "machine learning gardening",
    )

    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine gardening",
        match_mode="filtered_or",
    )

    assert hits

    assert all(hit.document_id == dataset.id for hit in hits)


def test_filtered_document_scope(session, dataset):
    other = create_document(
        session,
        dataset.workspace_id,
    )

    add_sparse_chunk(
        session,
        other,
        1,
        "machine gardening",
    )

    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine gardening",
        document_ids=(other.id,),
        match_mode="filtered_or",
    )

    assert len(hits) == 1
    assert hits[0].document_id == other.id


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_filtered_ineligible_documents(session, dataset, status):
    excluded = create_document(
        session,
        dataset.workspace_id,
        status=status,
    )

    add_sparse_chunk(
        session,
        excluded,
        1,
        "machine gardening",
    )

    hits = sparse_search(
        session,
        dataset.workspace_id,
        "machine gardening",
        match_mode="filtered_or",
    )

    assert hits

    assert all(hit.document_id != excluded.id for hit in hits)


def test_operator_input_is_literal(session, dataset):
    first = sparse_search(
        session,
        dataset.workspace_id,
        "machine | gardening",
        match_mode="filtered_or",
    )

    second = sparse_search(
        session,
        dataset.workspace_id,
        "machine gardening",
        match_mode="filtered_or",
    )

    assert first == second
