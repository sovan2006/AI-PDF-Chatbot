import os
import unicodedata
from collections import defaultdict
from functools import reduce
from statistics import mean

import pytest
from retrieval_quality_dataset import TOPICS
from retrieval_quality_metrics import evaluate_ranking
from sqlalchemy import func, literal_column, select
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session
from test_retrieval_dense import create_document
from test_retrieval_sparse import add_sparse_chunk

from app.db.models import DocumentChunk
from app.retrieval.sparse import sparse_search
from app.schemas.retrieval import normalize_query

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)

LANGUAGES = ("en", "bn", "hi")

STOPWORDS = frozenset(
    """
    a an the is are was were be been being
    how what which when where why who whom
    do does did can could will would should
    of in on at to for from by with and or
    as it its this that these those i you we
    they he she whether

    কীভাবে কিভাবে কী কি কেন কখন কোথায়
    কে কোন করা করে হয় হয়ে হয়ে যায়
    এবং ও এর এই ঐ একটি জন্য থেকে দিয়ে

    कैसे क्या क्यों कौन कब कहाँ किस
    है हैं था थे थी का की के को
    से में पर और या एक इस उस लिए
    कर करें करता करती करते जाता जाती जाते
    ने
    """.split()
)


def query_lexemes(session, query):
    configuration = literal_column("'simple'::regconfig")

    vector = func.to_tsvector(
        configuration,
        normalize_query(query),
    )

    statement = select(func.tsvector_to_array(vector))

    return tuple(session.execute(statement).scalar_one())


def relaxed_ranking(
    session,
    document_id,
    query,
    *,
    remove_stopwords,
):
    configuration = literal_column("'simple'::regconfig")

    terms = query_lexemes(session, query)

    if remove_stopwords:
        terms = tuple(term for term in terms if term not in STOPWORDS)

    if not terms:
        return []

    queries = [func.plainto_tsquery(configuration, term) for term in terms]

    search_query = reduce(
        lambda left, right: left.op("||")(right),
        queries,
    )

    chunk = DocumentChunk

    search_vector = func.to_tsvector(
        configuration,
        chunk.text,
    )

    score = func.ts_rank_cd(
        search_vector,
        search_query,
        32,
    )

    statement = (
        select(chunk.chunk_index)
        .where(
            chunk.document_id == document_id,
            search_vector.bool_op("@@")(search_query),
        )
        .order_by(
            score.desc(),
            chunk.chunk_index.asc(),
        )
        .limit(5)
    )

    return list(session.execute(statement).scalars())


def summarize(rows):
    return {
        metric: mean(row[metric] for row in rows)
        for metric in (
            "hit",
            "precision",
            "recall",
            "mrr",
            "ndcg",
        )
    }


def show(metrics):
    return " | ".join(f"{key}={value:.4f}" for key, value in metrics.items())


def test_sparse_retrieval_quality_experiment(session):
    document = create_document(session)

    labels = {}
    queries = []
    results = defaultdict(list)
    language_results = defaultdict(list)

    try:
        index = 0

        for language in LANGUAGES:
            for topic, translations in TOPICS.items():
                passage, query = translations[language]

                index += 1

                passage = unicodedata.normalize(
                    "NFC",
                    passage,
                )

                add_sparse_chunk(
                    session,
                    document,
                    index,
                    passage,
                )

                labels[index] = (topic, language)

                queries.append((topic, language, query))

        session.flush()

        assert len(labels) == 18
        assert len(queries) == 18

        print("\n===== SPARSE STRATEGY EVALUATION =====")

        for topic, language, query in queries:
            relevant = {index for index, label in labels.items() if label[0] == topic}

            strict = sparse_search(
                session,
                document.workspace_id,
                query,
                limit=5,
            )

            rankings = {
                "strict_and": [hit.chunk_index for hit in strict],
                "relaxed_or": relaxed_ranking(
                    session,
                    document.id,
                    query,
                    remove_stopwords=False,
                ),
                "filtered_or": relaxed_ranking(
                    session,
                    document.id,
                    query,
                    remove_stopwords=True,
                ),
            }

            for strategy, ranked in rankings.items():
                assert len(ranked) == len(set(ranked))
                assert set(ranked).issubset(labels)

                metrics = evaluate_ranking(
                    ranked,
                    relevant,
                    k=5,
                )

                results[strategy].append(metrics)

                language_results[strategy, language].append(metrics)

                print(f"{topic}/{language}/{strategy}: {show(metrics)}")

        print("\n===== OVERALL STRATEGY COMPARISON =====")

        for strategy, rows in results.items():
            assert len(rows) == 18

            print(f"{strategy.upper()}: {show(summarize(rows))}")

        print("\n===== LANGUAGE-WISE COMPARISON =====")

        for (strategy, language), rows in language_results.items():
            assert len(rows) == 6

            print(f"{strategy.upper()}/{language}: {show(summarize(rows))}")

        print("\nSPARSE RETRIEVAL EXPERIMENT: COMPLETED")

    finally:
        session.rollback()

        print("DATABASE TRANSACTION: ROLLED BACK")
