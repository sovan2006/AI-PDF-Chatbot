import os
import unicodedata
from collections import defaultdict
from statistics import mean
from time import perf_counter

import pytest
from retrieval_quality_dataset import TOPICS
from retrieval_quality_metrics import evaluate_ranking
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session
from test_retrieval_dense import create_document
from test_retrieval_sparse import add_sparse_chunk

from app.db.models import DocumentChunkEmbedding
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings
from app.retrieval.dense import dense_search
from app.retrieval.hybrid import search_candidates
from app.retrieval.query import QueryEmbedder
from app.retrieval.settings import RetrievalSettings
from app.retrieval.sparse import sparse_search
from app.schemas.retrieval import RetrievalRequest
from app.services.embedding_worker import register_profile

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1"
    or os.getenv("DOCUMIND_RUN_EMBEDDING_TESTS") != "1",
    reason="Live retrieval evaluation requires explicit opt-in.",
)

LANGUAGES = ("en", "bn", "hi")
METHODS = ("dense", "sparse", "hybrid")

K = 5


def aggregate(rows):
    return {
        metric: mean(row[metric] for row in rows)
        for metric in (
            "hit",
            "precision",
            "recall",
            "mrr",
            "ndcg",
            "cross_recall",
        )
    }


def format_metrics(metrics):
    return " | ".join(f"{key}={value:.4f}" for key, value in metrics.items())


@pytest.mark.parametrize(
    "match_mode",
    ["strict", "filtered_or"],
)
def test_real_multilingual_retrieval_quality(
    session,
    match_mode,
):
    print(f"\nSPARSE MATCH MODE: {match_mode}")
    settings = RetrievalSettings(
        _env_file=None,
        enabled=True,
        sparse_match_mode=match_mode,
    )

    embedding_settings = EmbeddingSettings(
        _env_file=None,
        enabled=True,
    )

    start = perf_counter()

    engine = load_embedding_engine(embedding_settings)

    print(f"\nMODEL LOAD: {perf_counter() - start:.2f}s")

    assert engine.profile.profile_id == EMBEDDING_PROFILE.profile_id

    embedder = QueryEmbedder(
        settings=settings,
        embedding_settings=embedding_settings,
        loader=lambda _: engine,
    )

    corpus = []
    queries = []

    for language in LANGUAGES:
        for topic, translations in TOPICS.items():
            passage, query = translations[language]

            passage = unicodedata.normalize(
                "NFC",
                passage,
            )

            segments = engine.embed_chunk(passage)

            assert segments

            corpus.append((topic, language, passage, segments))

            queries.append(
                (
                    topic,
                    language,
                    query,
                    embedder.embed(query),
                )
            )

    assert len(corpus) == 18
    assert len(queries) == 18

    print("REAL PASSAGE EMBEDDINGS: 18")
    print("REAL QUERY EMBEDDINGS: 18")

    results = defaultdict(list)
    by_language = defaultdict(list)
    timings = defaultdict(list)

    try:
        profile_id = register_profile(
            session,
            EMBEDDING_PROFILE,
        )

        document = create_document(session)

        workspace_id = document.workspace_id
        document_id = document.id

        labels = {}

        for index, record in enumerate(corpus, start=1):
            topic, language, passage, segments = record

            chunk = add_sparse_chunk(
                session,
                document,
                index,
                passage,
            )

            labels[index] = (topic, language)

            for embedded in segments:
                segment = embedded.segment

                assert passage[segment.start_char : segment.end_char] == segment.text

                session.add(
                    DocumentChunkEmbedding(
                        document_id=document_id,
                        chunk_index=index,
                        profile_id=profile_id,
                        segment_index=segment.segment_index,
                        chunk_sha256=chunk.sha256,
                        segment_sha256=segment.sha256,
                        start_char=segment.start_char,
                        end_char=segment.end_char,
                        token_count=segment.token_count,
                        embedding=list(embedded.vector),
                    )
                )

        session.flush()

        print("\n===== PER-QUERY EVALUATION =====")

        for topic, language, query, query_embedding in queries:
            relevant = {index for index, label in labels.items() if label[0] == topic}

            cross_relevant = {
                index
                for index, label in labels.items()
                if label[0] == topic and label[1] != language
            }

            assert len(relevant) == 3
            assert len(cross_relevant) == 2

            start = perf_counter()

            dense = dense_search(
                session,
                workspace_id,
                query_embedding,
                limit=settings.dense_candidates,
            )

            timings["dense"].append((perf_counter() - start) * 1000)

            start = perf_counter()

            sparse = sparse_search(
                session,
                workspace_id,
                query,
                limit=settings.sparse_candidates,
                match_mode=match_mode,
            )

            timings["sparse"].append((perf_counter() - start) * 1000)

            start = perf_counter()

            hybrid = search_candidates(
                session,
                workspace_id,
                RetrievalRequest(
                    query=query,
                    top_k=K,
                ),
                query_embedding,
                settings,
            )

            timings["hybrid"].append((perf_counter() - start) * 1000)

            rankings = {
                "dense": dense,
                "sparse": sparse,
                "hybrid": hybrid.hits,
            }

            for method, hits in rankings.items():
                assert all(hit.document_id == document_id for hit in hits)

                ranked = [hit.chunk_index for hit in hits]

                assert set(ranked).issubset(labels)
                assert len(ranked) == len(set(ranked))

                metrics = evaluate_ranking(
                    ranked,
                    relevant,
                    k=K,
                )

                metrics["cross_recall"] = evaluate_ranking(
                    ranked,
                    cross_relevant,
                    k=K,
                )["recall"]

                results[method].append(metrics)

                by_language[method, language].append(metrics)

                print(f"{topic}/{language}/{method}: {format_metrics(metrics)}")

    finally:
        session.rollback()
        print("\nSYNTHETIC DATABASE TRANSACTION: ROLLED BACK")

    print("\n===== OVERALL QUALITY RESULTS =====")

    summary = {}

    for method in METHODS:
        assert len(results[method]) == 18

        metrics = aggregate(results[method])
        summary[method] = metrics

        print(f"{method.upper()}: {format_metrics(metrics)}")

        print(f"Mean search latency: {mean(timings[method]):.2f} ms")

    print("\n===== LANGUAGE-WISE RESULTS =====")

    for method in METHODS:
        for language in LANGUAGES:
            rows = by_language[method, language]

            assert len(rows) == 6

            metrics = aggregate(rows)

            print(f"{method.upper()}/{language}: {format_metrics(metrics)}")

    print("\n===== PROVISIONAL QUALITY GATES =====")

    failures = []

    thresholds = {
        "hit": 0.80,
        "recall": 0.60,
        "mrr": 0.60,
        "cross_recall": 0.50,
    }

    for method in ("dense", "hybrid"):
        for metric, minimum in thresholds.items():
            actual = summary[method][metric]

            passed = actual >= minimum

            print(
                f"{method}/{metric}: "
                f"{actual:.4f} >= {minimum:.2f} "
                f"{'PASS' if passed else 'FAIL'}"
            )

            if not passed:
                failures.append(f"{method}/{metric}: {actual:.4f}")

        for language in LANGUAGES:
            actual = aggregate(by_language[method, language])["hit"]

            if actual < 4 / 6:
                failures.append(f"{method}/{language}/hit: {actual:.4f}")

    assert not failures, "RETRIEVAL QUALITY GATES FAILED: " + "; ".join(failures)

    print("\nREAL MULTILINGUAL RETRIEVAL BENCHMARK: PASSED")
