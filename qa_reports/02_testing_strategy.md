# DocuMind AI — Software Testing Strategy

- **Pyramid Layers:** Deterministic unit tests -> real ChromaDB/PyPDF DB & corpus tests -> FastAPI TestClient API & security tests -> real offline `all-MiniLM-L6-v2` + BM25 + Hybrid 105-Q evaluation -> concurrency/scaling benchmark -> static analysis (Ruff, AST, WCAG math, `tsc`, `vite build`).
- **Isolation:** Temp upload/vectorstore dirs per test; `GOOGLE_API_KEY` unset; `HF_HUB_OFFLINE=1`; deterministic fake embedder for fast tests; real offline MiniLM marked `@pytest.mark.slow`; live Gemini tests marked `@pytest.mark.live`.
- **Entry/Exit Criteria:** Zero unresolved P0/P1, >=85% backend line / >=80% branch coverage, >=95% pass rate on applicable executed tests, clean SCA (`pip-audit`/`npm audit`/`trivy`), live RAGAS/DeepEval run approved.
