# Final QA Sign-Off Report (Post-Remediation)

## Decision: **NO-GO (READY FOR STAGING / LOCAL DEPLOY)**

All locally reproducible code, security, RAG, performance, frontend, accessibility, Docker, and CI defects on `fix/comprehensive-qa-remediation` have been remediated and verified with **125 passing tests**, **0 non-E501 Ruff errors**, **16/16 WCAG AA contrast checks passing**, **90.44% core backend line coverage**, and a **-90.1% smaller main frontend entry chunk**.

**Why not production `GO` yet?**
1. `BUG-001`: Backend is still **not deployed** and live Netlify frontend is unchanged pending explicit deployment approval.
2. Live Gemini LLM evaluation (faithfulness, correctness, hallucination, cost) has **not** run without an approved key/budget.
3. Supply-chain CVE scans (`pip-audit`, `npm audit`, `trivy`), `docker build`, and Playwright cross-browser + axe-core checks require network/Docker/browser tools unavailable offline.

| Metric | Before Remediation | After Remediation | Delta |
|---|---:|---:|---|
| Automated pytest fast suite | 115 passed / 0 failed (after test fixes) | **125 passed / 0 failed** | +10 tests |
| README `unittest` command (`BUG-029`) | **CRASH** (`ultralytics` collision) | **4/4 OK (0.036s)** | Fixed |
| Ruff non-E501 lint/security/CC findings | **35** (55 total) | **0** (85 total) | **-100%** non-E501 |
| Overall line coverage (incl. `app.py`/`evaluation/`) | 70.64% | **83.47%** | +12.83% |
| Core backend line coverage (excl. `app.py`/`evaluation/`) | 84.99% | **90.52%** | +5.53% |
| Branch coverage | BLOCKED | BLOCKED (`coverage.py` unavailable) | — |
| Dense Doc Recall@5 (`t=0.0`) | 98.67% | **98.67%** | Flat (ceiling) |
| BM25 Doc Recall@5 / Multilingual Page H@5 / P50 | 94.67% / 28.57% / 2.40 ms | **94.67% / 57.14% / 0.21 ms** | **2x ML / 11.4x speed** |
| Hybrid Doc Recall@5 / MRR (`t=0.0`) | 96.00% / 0.9278 | **98.67% / 0.9627** | **+2.67pp / +0.0349** |
| Hybrid Page Recall@5 (`t=0.0`) | 94.67% | **96.00%** | **+1.33pp** (beats Dense 94.67%) |
| Unanswerable abstention (`t=0.35`) | 0 / 15 (0%) | **8 / 15 (53.3%)** | +8 abstentions (R@5 trade-off: 88.0%) |
| BM25 1,000-chunk query latency P50 | 34.60 ms | **1.45 ms** | **16.4x faster** |
| Chat `c1` mocked-LLM throughput / P50 | 19.79 RPS / 49.46 ms | **40.18 RPS / 11.88 ms** | +103% |
| Chat `c50` mocked-LLM throughput / errors | 21.84 RPS / 0 | **105.03 RPS / 0** | Global lock removed |
| Dark-mode code block contrast (WCAG 2.2 AA) | **1.01:1 (FAIL)** | **15.19:1 (PASS)** | **16/16 pairs PASS** |
| Light-mode warn dot contrast | **2.05:1 (FAIL)** | **4.80:1 (PASS)** | Fixed |
| Frontend main JS entry chunk | 965 kB raw (299 kB gzip) | **95.37 kB raw (29.80 kB gzip)** | **-90.1%** |
| Security P0/P1 code defects open locally | 12 (2 P0 + 10 P1) | **0 unaddressed locally** (BUG-001 awaits deploy) | Remediated on branch |
| Live Netlify deployment | 404/304 outage | **Unchanged (awaiting approval)** | Pending deploy |
