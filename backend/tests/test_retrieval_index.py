import json
import os

import pytest
from sqlalchemy import text
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)

INDEX = "ix_document_chunks_fts"


def test_full_text_index_exists(session):
    result = session.execute(
        text(
            """
            SELECT
                am.amname AS method,
                i.indisvalid AS valid,
                i.indisready AS ready,
                pg_get_indexdef(idx.oid) AS definition
            FROM pg_index AS i
            JOIN pg_class AS idx
                ON idx.oid = i.indexrelid
            JOIN pg_class AS tbl
                ON tbl.oid = i.indrelid
            JOIN pg_namespace AS ns
                ON ns.oid = tbl.relnamespace
            JOIN pg_am AS am
                ON am.oid = idx.relam
            WHERE ns.nspname = 'documind'
              AND tbl.relname = 'document_chunks'
              AND idx.relname = :index_name
            """
        ),
        {"index_name": INDEX},
    ).one()

    assert result.method == "gin"
    assert result.valid is True
    assert result.ready is True

    assert "to_tsvector" in result.definition
    assert "'simple'" in result.definition


def walk_plan(node):
    yield node

    for child in node.get("Plans", []):
        yield from walk_plan(child)


@pytest.mark.parametrize(
    "query",
    ["machine learning", "বাংলা", "हिंदी"],
)
def test_full_text_index_is_eligible(session, query):
    session.execute(text("SET LOCAL enable_seqscan = off"))

    plan = session.execute(
        text(
            """
            EXPLAIN (FORMAT JSON)
            SELECT document_id, chunk_index
            FROM documind.document_chunks
            WHERE to_tsvector(
                'simple'::regconfig,
                text
            ) @@ plainto_tsquery(
                'simple'::regconfig,
                :query
            )
            """
        ),
        {"query": query},
    ).scalar_one()

    if isinstance(plan, str):
        plan = json.loads(plan)

    nodes = list(walk_plan(plan[0]["Plan"]))

    assert any(node.get("Index Name") == INDEX for node in nodes), nodes
