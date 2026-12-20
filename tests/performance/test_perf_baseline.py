"""Controlled local performance, concurrency, lock contention, and memory baseline tests."""
from __future__ import annotations

import json
import math
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import psutil
import pytest
from langchain_core.documents import Document

from rag.bm25_retriever import BM25Retriever
from rag.vector_store import VectorStoreManager


ROOT = Path(__file__).resolve().parent.parent.parent
PERF_PATH = ROOT / "qa_reports" / "remediation" / "perf_after.json"


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return round(s[min(len(s) - 1, max(0, math.ceil(p / 100 * len(s)) - 1))], 2)


def _run_scenario(fn, total_requests: int, workers: int) -> dict:
    lats = []
    errors = 0
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(fn) for _ in range(total_requests)]
        for f in futs:
            st = time.perf_counter()
            try:
                ok = f.result()
                if not ok:
                    errors += 1
            except Exception:
                errors += 1
            lats.append((time.perf_counter() - st) * 1000.0)
    elapsed = time.perf_counter() - t0
    return {
        "workers": workers,
        "requests": total_requests,
        "errors": errors,
        "error_rate": round(errors / total_requests, 4),
        "elapsed_s": round(elapsed, 3),
        "rps": round(total_requests / max(elapsed, 1e-6), 2),
        "p50_ms": _pct(lats, 50),
        "p90_ms": _pct(lats, 90),
        "p95_ms": _pct(lats, 95),
        "p99_ms": _pct(lats, 99),
    }


@pytest.mark.performance
def test_api_concurrency_bm25_scaling_and_memory(isolated_api_client, tmp_path, det_embedder, pdf_paths, monkeypatch):
    import documind_api as api
    monkeypatch.setenv("DOCUMIND_RATE_LIMIT_PER_MIN", "0")
    monkeypatch.setenv("DOCUMIND_HEAVY_RATE_LIMIT_PER_MIN", "0")
    api.rate_limiter.reset()
    client, doc_svc, rag_svc, mock_llm = isolated_api_client
    proc = psutil.Process()
    rss_start_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    tracemalloc.start()

    # Upload 3 core PDFs and measure upload time
    upload_timings = {}
    for fname in ["research_transformer.pdf", "cloud_security_policy.pdf", "large_multi_page_120p.pdf"]:
        p = pdf_paths[fname]
        t0 = time.perf_counter()
        r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
        dt = (time.perf_counter() - t0) * 1000.0
        assert r.status_code == 200 and r.json()["results"][0]["status"] == "indexed"
        upload_timings[fname] = {
            "ms": round(dt, 2),
            "bytes": p.stat().st_size,
            "pages": r.json()["results"][0]["pages"],
            "chunks": r.json()["results"][0]["chunks"],
        }

    # Measure single-user baseline
    health_scenarios = {}
    chat_scenarios = {}
    for w, n in [(1, 10), (5, 25), (10, 40), (25, 50), (50, 50)]:
        health_scenarios[f"c{w}"] = _run_scenario(lambda: client.get("/api/health").status_code == 200, n, w)
        chat_scenarios[f"c{w}"] = _run_scenario(
            lambda: client.post("/api/chat", json={"question": "d_model attention"}).status_code == 200,
            max(10, min(n, 30)),
            w,
        )

    # Measure BM25 full-collection rebuild scaling across chunk counts
    bm25_scaling = {}
    for count in (50, 200, 1000):
        vs = VectorStoreManager(persist_directory=str(tmp_path / f"bm25_{count}"))
        docs = [Document(page_content=f"Document chunk {i} distributed vector indexing policy revenue {i%17}",
                         metadata={"source": f"/d/f{i%10}.pdf", "page": i % 20, "chunk_index": i})
                for i in range(count)]
        embs = det_embedder.generate_embeddings([d.page_content for d in docs])
        vs.add_documents(docs, embs)
        bm25 = BM25Retriever(vs)
        t_list = []
        for _ in range(5):
            t0 = time.perf_counter()
            bm25.retrieve("distributed vector policy", top_k=5)
            t_list.append((time.perf_counter() - t0) * 1000.0)
        bm25_scaling[str(count)] = {"p50_ms": _pct(t_list, 50), "p95_ms": _pct(t_list, 95)}

    current_py_mb, peak_py_mb = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_end_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

    report = {
        "note": "Deterministic embeddings + mocked LLM (no live Gemini network cost). Real FastAPI + real ChromaDB + real PyPDF + real BM25.",
        "memory_mb": {
            "rss_start": rss_start_mb,
            "rss_end": rss_end_mb,
            "rss_delta": round(rss_end_mb - rss_start_mb, 2),
            "python_current": round(current_py_mb / (1024 * 1024), 2),
            "python_peak": round(peak_py_mb / (1024 * 1024), 2),
        },
        "upload_timings": upload_timings,
        "health_concurrency": health_scenarios,
        "chat_concurrency_mocked_llm": chat_scenarios,
        "bm25_rebuild_scaling": bm25_scaling,
    }
    PERF_PATH.parent.mkdir(parents=True, exist_ok=True)
    PERF_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert health_scenarios["c1"]["error_rate"] == 0.0
    assert chat_scenarios["c1"]["error_rate"] == 0.0
