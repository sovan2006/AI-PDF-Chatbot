# Test Execution Report

- **Fast Automated Suite (pytest -m "not live and not slow"):** `115` tests | `0` failures | `0` errors | `0` skipped | `34.97s` (JUnit: `qa_reports/junit_results.xml`)
- **Slow Real-Model Suite (task-207):** 2/2 passed (105-Q MiniLM+ChromaDB+BM25+Hybrid eval + `EmbeddingManager` ST 3.4.1 crash regression check)
- **Baseline Repo Suite:** `pytest tests/test_documind_api.py` 4/4 passed; `unittest discover -s tests` 4/4 passed; README's `python -m unittest tests/test_documind_api.py` FAILED (`BUG-029`)
- **Frontend Build:** `tsc --noEmit` PASS (0 errors); `vite build` PASS (`index-VtMqQl62.js` = 965 KB raw / 299 KB gzip)
- **Static & Math Checks:** Ruff 0.14.4 (`55` findings); WCAG contrast math (2 failing pairs in dark/light); TOML/JSON valid.
