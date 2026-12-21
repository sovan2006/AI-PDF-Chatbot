# Before-and-After Comparison

| Metric | Original Baseline (`c4fb52f`) | Prior Remediation (`cea9944`) | Final Branch (`fix/end-to-end-production-readiness`) |
|---|---:|---:|---:|
| Pytest fast suite | N/A (only 4 unittest, crashing) | 125 passed | **142 passed / 0 failed** |
| README `unittest` suite | CRASH (`ultralytics` collision) | 4/4 OK | **4/4 OK** |
| Frontend unit tests (`node --test`) | None | None | **4/4 PASS** |
| Core backend line coverage | 90.52% | 90.52% | **90.35%** |
| Branch coverage | BLOCKED | BLOCKED | **BLOCKED (`coverage.py` unavailable)** |
| Ruff non-E501 errors | 35 (55 total) | 0 | **0 (`pyproject.toml` + CI aligned)** |
| `langchain-community` warning | Present | Present | **0 (migrated to `pypdf.PdfReader`)** |
| `pytest-asyncio` warning | Present | Present | **0 (configured in `pyproject.toml`)** |
| Hybrid Doc R@5 (`val`, `t=0.35` / `t=0.25`) | 96.00% (`t=0` ignored) | 88.00% (`t=0.35`) | **88.00% (`t=0.35`) / 96.00% (`t=0.25`)** |
| Hybrid Doc/Page R@5/MRR (`held-out 25-Q`, `t=0.25`) | N/A | N/A | **95.45% / 95.45% / 0.9545** |
| BM25 1,000-chunk P50 | 33.08 ms | 1.45 ms | **0.82 ms (warm)** |
| Chat `c1` mocked-LLM RPS / P50 | 19.79 / 49.46 ms | 40.18 / 11.88 ms | **47.49 / 12.07 ms** |
| Spike `50w / 100 reqs` errors | N/A | N/A | **0 errors (102.53 RPS)** |
| Main frontend entry chunk | 965 kB raw | 95.37 kB raw | **97.19 kB raw (`30.39 kB` gzip)** |
| Persistence + restart E2E | N/A | N/A | **39/39 PASS** |
| WCAG AA contrast pairs | 2 failures (`1.01:1`, `2.05:1`) | 16/16 PASS | **16/16 PASS** |
| Total tracked defects | 33 baseline | 29 FIXED, 2 MIT, 2 PARTIAL | **+10 new defects (`NEW-001`..`NEW-010`) ALL FIXED** |
