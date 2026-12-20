"""RAG pipeline evaluation across all 105 labeled questions using real ChromaDB, MiniLM, and BM25."""
from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

import pytest

from rag.bm25_retriever import BM25Retriever
from rag.hybrid_retriever import HybridRetriever
from rag.retriever import RAGRetriever
from services.document_service import DocumentService
from conftest import EVAL_DATASET_PATH


ROOT = Path(__file__).resolve().parent.parent.parent
REPORT_PATH = ROOT / "qa_reports" / "rag_eval_results.json"

CORE_DOCS = [
    "research_transformer.pdf",
    "cloud_security_policy.pdf",
    "quarterly_financial_report.pdf",
    "multilingual_handbook.pdf",
    "medical_clinical_protocol.pdf",
    "equations_and_links.pdf",
    "prompt_injection.pdf",
]


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, math.ceil(p / 100.0 * len(s)) - 1))
    return round(s[idx], 2)


def _doc_matches(result: dict, expected_doc: str, expected_page: int | None) -> bool:
    src = Path((result.get("metadata") or {}).get("source", "")).name
    if expected_doc in ("none", "multi"):
        return False
    if src != expected_doc:
        return False
    if expected_page is not None:
        raw_page = (result.get("metadata") or {}).get("page")
        if isinstance(raw_page, int) and (raw_page + 1) != expected_page:
            return False
    return True


def _doc_only_matches(result: dict, expected_doc: str) -> bool:
    return Path((result.get("metadata") or {}).get("source", "")).name == expected_doc


def _eval_retriever(retriever, dataset: list[dict], top_k: int = 5, mode: str = "hybrid") -> dict:
    latencies = []
    answerable = []
    unanswerable = []
    per_question = []
    by_category = defaultdict(list)

    for rec in dataset:
        t0 = time.perf_counter()
        if mode == "dense":
            hits = retriever.retrieve(rec["question"], top_k=top_k, score_threshold=-1.0)
        else:
            hits = retriever.retrieve(rec["question"], top_k=top_k)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        latencies.append(dt_ms)

        combined_text = " ".join(h.get("document", "") for h in hits).lower()
        kws = rec.get("expected_keywords") or []
        kw_recall = (sum(1 for kw in kws if kw.lower() in combined_text) / len(kws)) if kws else None

        exp_doc = rec["source_document"]
        exp_page = rec["expected_page"]
        doc_rank = None
        page_rank = None
        doc_hit_count = 0
        for rank, h in enumerate(hits, start=1):
            if exp_doc not in ("none", "multi"):
                if _doc_only_matches(h, exp_doc):
                    doc_hit_count += 1
                    if doc_rank is None:
                        doc_rank = rank
                if _doc_matches(h, exp_doc, exp_page) and page_rank is None:
                    page_rank = rank

        top1_sim = hits[0].get("similarity_score") if hits else None
        top1_file = Path((hits[0].get("metadata") or {}).get("source", "")).name if hits else None
        top1_page = ((hits[0].get("metadata") or {}).get("page") + 1) if (hits and isinstance((hits[0].get("metadata") or {}).get("page"), int)) else None

        row = {
            "question_id": rec["question_id"],
            "category": rec["category"],
            "difficulty": rec["difficulty"],
            "expected_doc": exp_doc,
            "expected_page": exp_page,
            "retrieved_count": len(hits),
            "top1_file": top1_file,
            "top1_page": top1_page,
            "top1_similarity": round(top1_sim, 4) if top1_sim is not None else None,
            "doc_hit_at_5": doc_rank is not None,
            "page_hit_at_5": page_rank is not None,
            "doc_rank": doc_rank,
            "page_rank": page_rank,
            "precision_at_5_doc": round(doc_hit_count / max(1, len(hits)), 4),
            "keyword_recall_at_5": round(kw_recall, 4) if kw_recall is not None else None,
            "latency_ms": round(dt_ms, 2),
        }
        per_question.append(row)
        by_category[rec["category"]].append(row)
        if exp_doc not in ("none", "multi"):
            answerable.append(row)
        elif exp_doc == "none":
            unanswerable.append(row)

    def _agg(rows: list[dict], key_hit: str, key_rank: str) -> dict:
        n = len(rows)
        if n == 0:
            return {}
        hit1 = sum(1 for r in rows if r[key_rank] == 1) / n
        hit3 = sum(1 for r in rows if r[key_rank] is not None and r[key_rank] <= 3) / n
        hit5 = sum(1 for r in rows if r[key_hit]) / n
        mrr = sum((1.0 / r[key_rank]) if r[key_rank] else 0.0 for r in rows) / n
        # Binary NDCG@5 assuming 1 relevant item (page or doc)
        ndcg = sum((1.0 / math.log2(r[key_rank] + 1)) if r[key_rank] else 0.0 for r in rows) / n
        prec5 = sum(r["precision_at_5_doc"] for r in rows) / n
        kw_vals = [r["keyword_recall_at_5"] for r in rows if r["keyword_recall_at_5"] is not None]
        kw_rec = sum(kw_vals) / len(kw_vals) if kw_vals else 0.0
        return {
            "count": n,
            "hit_rate_at_1": round(hit1, 4),
            "hit_rate_at_3": round(hit3, 4),
            "hit_rate_at_5": round(hit5, 4),
            "recall_at_5": round(hit5, 4),
            "precision_at_5_doc": round(prec5, 4),
            "mrr": round(mrr, 4),
            "ndcg_at_5": round(ndcg, 4),
            "keyword_recall_at_5": round(kw_rec, 4),
        }

    # Check how often unanswerable queries STILL returned chunks with score < 0.35 (BUG-004 impact)
    unans_returned = sum(1 for r in unanswerable if r["retrieved_count"] > 0)
    unans_below_035 = sum(1 for r in unanswerable if r["top1_similarity"] is not None and r["top1_similarity"] < 0.35)

    cat_summary = {}
    for cat, rows in sorted(by_category.items()):
        ans_rows = [r for r in rows if r["expected_doc"] not in ("none", "multi")]
        kw_vals = [r["keyword_recall_at_5"] for r in rows if r["keyword_recall_at_5"] is not None]
        cat_summary[cat] = {
            "count": len(rows),
            "doc_hit_at_5": round(sum(1 for r in ans_rows if r["doc_hit_at_5"]) / len(ans_rows), 4) if ans_rows else None,
            "page_hit_at_5": round(sum(1 for r in ans_rows if r["page_hit_at_5"]) / len(ans_rows), 4) if ans_rows else None,
            "keyword_recall_at_5": round(sum(kw_vals) / len(kw_vals), 4) if kw_vals else None,
            "avg_retrieved_chunks": round(sum(r["retrieved_count"] for r in rows) / len(rows), 2),
        }

    return {
        "mode": mode,
        "top_k": top_k,
        "single_doc_metrics_doc_level": _agg(answerable, "doc_hit_at_5", "doc_rank"),
        "single_doc_metrics_page_level": _agg(answerable, "page_hit_at_5", "page_rank"),
        "unanswerable_total": len(unanswerable),
        "unanswerable_returned_chunks": unans_returned,
        "unanswerable_top1_sim_below_035": unans_below_035,
        "latency_ms": {
            "p50": _percentile(latencies, 50),
            "p90": _percentile(latencies, 90),
            "p95": _percentile(latencies, 95),
            "p99": _percentile(latencies, 99),
            "mean": round(sum(latencies) / len(latencies), 2),
        },
        "by_category": cat_summary,
        "per_question": per_question,
    }


@pytest.mark.rag
@pytest.mark.slow
def test_full_105_question_rag_retrieval_comparison(tmp_dirs, real_embedding_manager, pdf_paths):
    uploads, vectorstore = tmp_dirs
    dataset = json.loads(EVAL_DATASET_PATH.read_text(encoding="utf-8"))
    assert len(dataset) == 105

    class DiskFile:
        def __init__(self, path: Path):
            self.name = path.name
            self._data = path.read_bytes()
        def getvalue(self):
            return self._data

    t_idx = time.perf_counter()
    with patch("services.document_service.EmbeddingManager", return_value=real_embedding_manager):
        svc = DocumentService(str(uploads), str(vectorstore))
    ingest_stats = []
    for name in CORE_DOCS:
        res = svc.process_uploaded_file(DiskFile(pdf_paths[name]))
        ingest_stats.append({k: res[k] for k in ("status", "filename", "pages", "chunks", "embeddings")})
        assert res["status"] == "indexed"
    total_index_s = round(time.perf_counter() - t_idx, 3)

    dense = RAGRetriever(real_embedding_manager, svc.vector_store)
    bm25 = BM25Retriever(svc.vector_store)
    hybrid = HybridRetriever(dense, bm25, dense_weight=0.7, bm25_weight=0.3, rrf_k=60)

    results = {
        "embedding_model": real_embedding_manager.model_name,
        "embedding_dimension": real_embedding_manager.embedding_dimension,
        "chunk_size": svc.chunk_size,
        "chunk_overlap": svc.chunk_overlap,
        "corpus_docs": ingest_stats,
        "total_chunks": svc.vector_store.get_collection_count(),
        "total_index_seconds": total_index_s,
        "dataset_size": len(dataset),
        "dense": _eval_retriever(dense, dataset, top_k=5, mode="dense"),
        "bm25": _eval_retriever(bm25, dataset, top_k=5, mode="bm25"),
        "hybrid": _eval_retriever(hybrid, dataset, top_k=5, mode="hybrid"),
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    # Sanity assertions (do not fake targets — assert real pipeline functioned cleanly)
    assert results["hybrid"]["single_doc_metrics_doc_level"]["hit_rate_at_5"] >= 0.6
    assert results["total_chunks"] >= 20
