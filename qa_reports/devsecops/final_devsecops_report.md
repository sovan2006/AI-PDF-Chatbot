# DocuMind AI — DevSecOps Remediation & Verification Report

**Date:** 2026-12-21  
**Repository:** [sovan2006/AI-PDF-Chatbot](https://github.com/sovan2006/AI-PDF-Chatbot)  
**Active Branch / PR:** `fix/end-to-end-production-readiness` / [PR #3](https://github.com/sovan2006/AI-PDF-Chatbot/pull/3) (PR #2 untouched; `main` untouched; no merge or production deploy executed)  
**Baseline Commit (pre-remediation):** `a6276fe` (CI runs [`50831537571`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50831537571) push & [`50831551976`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50831551976) pull_request)  
**Latest Verified Code Commit:** `dfe8e9f` (CI run [`50850602079`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50850602079) pull_request)  
**Pre-existing User Edit Preserved:** `rag/rag_generator.py` line 73 (`score_threshold: float = 0.35` → `0.25`) was left unstaged and untouched throughout.

---

## 1. Executive Summary

- **Verdict: `BLOCKED FOR PRODUCTION`**
- Security gates were **kept strictly blocking** (no `continue-on-error`, no `--ignore-unfixed`, no global CVE ignores).
- `pip-audit` vulnerabilities dropped from **197 entries across 15 packages → 9 raw entries (8 unique advisory IDs) across 2 packages** (`-95.4%`), eliminating **all 188 fixable/removed-package entries**. Every remaining entry (`chromadb==1.5.9`, `orjson==3.13.0`) has zero upstream fixes on PyPI (`fix_versions=[]`).
- Trivy Python container vulnerabilities dropped from **100 (`91 HIGH, 9 CRITICAL`) → 5 (`3 HIGH, 2 CRITICAL`)** (`-95.0%`): 4 unfixed `chromadb 1.5.9` + 1 `setuptools 70.3.0` (`CVE-2025-47273`, path pending inspection; `setuptools 84.2.1` is installed in both `/usr/local/...` and `/opt/venv/...`).
- Trivy Debian 13.8 OS vulnerabilities remain **51 unfixed HIGH, 0 CRITICAL, 0 fixed** after `apt-get upgrade -y`.
- **All previously skipped quality gates now execute and PASS:** `secret-scan` (Gitleaks PR scan, `0` leaks), `frontend-quality-and-build` (`npm audit --audit-level=high`, unit tests, `tsc`, Vite build), `backend-quality-and-tests` (`pip check`, Ruff, Mypy, Bandit, `unittest` 4/4, `pytest` **142/142** with **90.08% line / 81.30% branch coverage**, real MiniLM RAG eval), Docker build (`635 MB` compressed / `2.81 GB` unpacked), live container smoke test (`HEALTH`, `READY`, `401`, `200`, `409`), and CycloneDX 1.6 SBOM (`282` components).
- Duplicate `push` + `pull_request` CI runs were eliminated via event scoping and `concurrency` cancel-in-progress.

---

## 2. Root Causes & Resolutions

| # | Severity | Issue | Root Cause | Resolution | Status |
|---|---|---|---|---|---|
| 1 | P0 | `pip-audit`: 197 vulns / 15 pkgs | Unsplit `requirements.txt` shipped `streamlit`, `GitPython`, `pillow`, `langchain-community`, `langgraph-sdk` into prod plus outdated pins | Split into `requirements.txt` (minimal prod), `constraints.txt` (PyPI-verified security floors), `requirements-ui.txt`, `requirements-dev.txt`, `requirements-api.txt` alias (`bb1c1c1`, `e9a3869`) | **Mitigated (188 eliminated; 9 unfixed upstream)** |
| 2 | P0 | Trivy Python: 91 HIGH, 9 CRITICAL | Same bloated/outdated Python env in single-stage Docker image | Multi-stage `Dockerfile` installing only `constraints.txt` + `requirements.txt` + CPU-only `torch==2.13.0` (`bb1c1c1`, `e9a3869`) | **Mitigated (95 eliminated; 4 unfixed + 1 `setuptools 70.3.0` to inspect)** |
| 3 | P1 | Trivy Debian 13.8: 51 HIGH OS vulns | Upstream Debian 13.8 base packages (`libsqlite3-0`, `util-linux`, `bsdutils`, etc.) have no published patches | Added `apt-get upgrade -y` in both Docker stages; verified `fixed=0, unfixed=51` | **Blocked upstream (0 fixes available)** |
| 4 | P1 | Gitleaks fails on `pull_request` (`50831551976`) | Missing `GITHUB_TOKEN` env var & `pull-requests: read` permission (`GITHUB_TOKEN is now required to scan pull requests`) | Added `GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}` and `pull-requests: read` (`bb1c1c1`); replaced literal smoke token header with ephemeral `secrets.token_hex(16)` + Python `urllib.request` and added 2 exact `bb1c1c1` false-positive fingerprints to `.gitleaksignore` (`e9a3869`) | **FIXED (PASS in 6s, `0` SARIF results)** |
| 5 | P1 | Tests/coverage/RAG/smoke tests skipped | Blocking `pip-audit` and `trivy` ran inline *before* tests and container smoke test | Split `dependency-audit` into its own parallel blocking job; moved Docker smoke test + SBOM + full Trivy JSON before the blocking Trivy gate (`bb1c1c1`) | **FIXED (all tests/smoke run & pass; security gates stay blocking)** |
| 6 | P1 | Ubuntu `test_reg_ready_detects_corrupted_vectorstore_sqlite` returned `200` (`50840876220`) | `SELECT 1` on corrupted SQLite file did not read the DB header on Ubuntu's SQLite build | Changed `/api/ready` probe in `documind_api.py:280` to `SELECT name FROM sqlite_master LIMIT 1` (`e9a3869`) | **FIXED (142/142 PASS)** |
| 7 | P2 | Docker smoke test timed out on `s_auth` (`50848173217`) | 5s `urllib` timeout aborted cold lazy load of `SentenceTransformer('all-MiniLM-L6-v2')` + ChromaDB | Raised smoke test timeout to `60s`, logged `cold_load_s`, added `trap cleanup EXIT` (`dfe8e9f`) | **FIXED (`AUTH=200`, `cold_load_s=3.81`)** |
| 8 | P2 | Duplicate `push` + `pull_request` CI runs | Both `push` and `pull_request` fired on PR branches without concurrency group | Scoped `push: [main]`, `pull_request: [main]`, `workflow_dispatch`, plus `concurrency` cancel-in-progress; SHA-pinned all 6 Actions (`bb1c1c1`) | **FIXED (verified single PR run)** |

---

## 3. Modified Files (`a6276fe..dfe8e9f` + docs commit)

- **Code & config:** `.dockerignore`, `.github/workflows/ci.yml`, `.gitleaksignore` (new), `Dockerfile`, `constraints.txt` (new), `documind_api.py`, `requirements.txt`, `requirements-api.txt`, `requirements-dev.txt` (new), `requirements-ui.txt` (new)
- **Docs & report:** `README.md`, `DEPLOYMENT.md`, `qa_reports/devsecops/final_devsecops_report.md` (new)
- **Untouched pre-existing edit:** `rag/rag_generator.py`

---

## 4. Dependency Versions Before & After

Source: baseline `a6276fe:requirements.txt` / run `50831537571` vs CycloneDX SBOM from run `50850602079`.

| Package | Before (`a6276fe`) | After (Image SBOM `50850602079`) | Direct / Transitive | Outcome |
|---|---|---|---|---|
| `pillow` | `12.3.0` (42 vulns) | Removed | Transitive (Streamlit) | Eliminated from prod image |
| `filelock` | `3.29.7` (36 vulns) | `4.6.1` | Transitive | 0 vulns |
| `GitPython` | `3.1.51` (35 vulns) | Removed | Transitive (Streamlit) | Eliminated from prod image |
| `pypdf` | `6.14.2` (34 vulns) | `6.21.4` | Direct | 0 vulns |
| `aiohttp` | `3.14.1` (23 vulns) | `3.14.5` | Transitive | 0 vulns |
| `chromadb` | `1.5.9` (5 entries) | `1.5.9` (latest on PyPI) | Direct | **4 unique unfixed upstream CVEs** |
| `pyasn1` | `0.6.4` (4 vulns) | `0.6.5` | Transitive | 0 vulns |
| `urllib3` | `2.7.0` (3 vulns) | `2.8.0` (pip vendor) / `2.8.1` (venv) | Transitive | 0 vulns |
| `oauthlib` | `3.3.1` (3 vulns) | `4.0.1` | Transitive | 0 vulns |
| `orjson` | `3.11.9` (3 vulns) | `3.13.0` (latest on PyPI) | Transitive (`chromadb`) | **4 unique unfixed upstream advisories** |
| `certifi` | `2026.6.17` (2 vulns) | `2026.10.23` (pip vendor) / `2026.11.20` (venv) | Transitive | 0 vulns |
| `cryptography` | `49.0.0` (2 vulns) | `51.0.1` | Transitive | 0 vulns |
| `langgraph-sdk` | `0.4.2` (2 vulns) | Removed | Transitive (`langchain`) | Eliminated from prod image |
| `opentelemetry-api` | `1.43.0` (2 vulns) | `1.46.2` | Transitive (`chromadb`) | 0 vulns |
| `opentelemetry-sdk` | `1.43.0` | `1.46.2` | Transitive (`chromadb`) | 0 vulns |
| `multidict` | `6.7.1` (1 vuln) | `7.3.0` | Transitive | 0 vulns |
| `yarl` | `1.24.2` | `1.25.1` | Transitive | 0 vulns |
| `streamlit` | `1.59.2` | Removed (`requirements-ui.txt`) | Optional UI | Excluded from prod image |
| `fastapi` | — (`>=0.135`) | `0.168.4` | Direct | Installed |
| `google-genai` | `2.11.0` | `2.34.0` | Direct | Installed |
| `sentence-transformers` | `5.6.0` | `5.7.0` | Direct | Installed |
| `setuptools` | unpinned (base image) | `84.2.1` (venv & `/usr/local`); Trivy also sees `70.3.0` (no `FilePath`) | Packaging | **Requires path check** |
| `wheel` | base image | `0.46.3` / `0.48.0` | Packaging | 0 vulns |

---

## 5. Remaining Verified Advisory IDs (`50850602079`)

### `pip-audit` (`9` raw entries / `8` unique IDs, ALL `fix_versions=[]`)
- **`chromadb==1.5.9`** (5 raw entries / 4 unique IDs):
  - `PYSEC-2026-311` (`CVE-2026-45829`, `GHSA-f4j7-r4q5-qw2c`) — CRITICAL (reported twice in `pip-audit` feed) — pre-auth arbitrary code execution
  - `PYSEC-2026-3814` (`CVE-2026-45833`, `GHSA-36p7-vc44-83pf`) — CRITICAL — arbitrary code execution via code injection
  - `PYSEC-2026-3813` (`CVE-2026-45830`, `GHSA-2wm9-hf6c-p5cr`) — HIGH — unauthorized data manipulation
  - `PYSEC-2026-3815` (`CVE-2026-45831`, `GHSA-xph7-9rjv-w5fr`) — HIGH — unauthorized cross-tenant actions
  - *Compensating controls:* embedded local `PersistentClient` only (no Chroma HTTP server exposed), single-user `DOCUMIND_API_TOKEN` gate, `validate_filename`. Does **not** eliminate library-level risk.
- **`orjson==3.13.0`** (4 unique IDs, transitive via `chromadb`):
  - `PYSEC-2026-4403` (`CVE-2026-111182`, `GHSA-8w9h-qcf8-jg86`)
  - `PYSEC-2026-4404` (`CVE-2026-111186`, `GHSA-gxwc-9pfr-x84p`) — newly surfaced after `3.11.9` → `3.13.0`
  - `PYSEC-2026-4405` (`CVE-2026-111189`, `GHSA-xx49-6mph-j9xm`)
  - `PYSEC-2026-4406` (`CVE-2026-120506`, `GHSA-x24x-6cph-g679`)
- **Skipped by `pip-audit`:** `torch (2.13.0+cpu)` — not hosted on PyPI (CPU wheel index).

### Trivy Image Scan (`50850602079`)
- **Python (`python-pkg`):** `4` unfixed `chromadb 1.5.9` (`CVE-2026-45829`, `CVE-2026-45833` CRITICAL; `CVE-2026-45830`, `CVE-2026-45831` HIGH) + `1` fixable `setuptools 70.3.0` (`CVE-2025-47273` HIGH, fixed in `78.1.1`; no `FilePath` in SBOM — inspect inside container when Docker is available). Note: Trivy does not currently flag `orjson 3.13.0`.
- **Debian 13.8 (`debian`):** `51` unfixed HIGH, `0` CRITICAL, `0` fixed (top packages: `libsqlite3-0` (6), `bsdutils` (4), `libblkid1` (4), `liblastlog2-2` (4), `libmount1` (4), `libsmartcols1` (4), `libuuid1` (4), `login` (4), `mount` (4), `util-linux` (4), `dpkg` (1), `libacl1` (1)).

### Frontend `npm audit` (`50850602079`)
- `0` high/critical (`npm audit --audit-level=high` PASS).
- `4` **low** severity: `katex 0.11.0 - 0.18.1` (`GHSA-238p-pmpm-9mq7`, transitive via `micromark-extension-math`/`remark-math`/`rehype-katex`; fix requires breaking `rehype-katex@1.2.0`).

---

## 6. Vulnerability Counts Before & After

| Scanner | Before (`50831537571`) | After (`50850602079`) | Delta |
|---|---|---|---|
| `pip-audit` (raw entries / pkgs) | `197` / `15` | `9` (`8` unique IDs) / `2` | **-188 (-95.4%)** |
| Trivy Python libs (`HIGH`/`CRIT`) | `100` (`91` / `9`) | `5` (`3` / `2`: 4 unfixed + 1 `setuptools`) | **-95 (-95.0%)** |
| Trivy Debian 13.8 OS (`HIGH`/`CRIT`) | `51` (`51` / `0`) | `51` (`51` / `0`, `fixed=0`) | `0` (upstream unfixed) |
| Gitleaks (`pull_request`) | FAIL (missing token) | **0 leaks** (PASS) | Resolved |
| `npm audit` (high/crit) | `0` (4 low) | `0` (4 low) | Unchanged |

---

## 7. Docker Image Size & Smoke Test

- **Baseline image size (`50831537571`):** Not measured (baseline CI did not run `docker image inspect`).
- **Multi-stage `documind-api:ci` (`50850602079`):** **`635,276,528` bytes (`635 MB` compressed / `2.81 GB` unpacked)**; CycloneDX 1.6 SBOM: **`282` components**.
- **Container smoke test (`50850602079`):** **PASS**
  - `GET /api/health` → `200 {"status":"online"}`
  - `GET /api/ready` → `200 {"status":"ready","checks":{"llm_key_configured":true,"uploads_writable":true,"vectorstore_writable":true,"vectorstore_readable":true,"auth_configured":true}}`
  - `GET /api/documents` (unauth) → `401`
  - `GET /api/documents` (auth, cold MiniLM + ChromaDB init) → `200` (`cold_load_s=3.81`)
  - `POST /api/chat` (zero docs) → `409 Conflict`

---

## 8. Test Execution Results (`50850602079`, mocked LLM)

- `pip check`: **No broken requirements found.**
- `ruff check`: **All checks passed!**
- `mypy --ignore-missing-imports`: **Success: no issues found in 19 source files**
- `bandit -ll`: **No issues identified.** (`0` `#nosec` skips)
- `unittest tests/test_documind_api.py`: **4/4 OK** (`0.110s`)
- `pytest -m "not live and not slow and not performance"`: **142 passed, 0 failed, 0 errors, 0 skipped** (`23.703s`, 3 deselected)
- `pytest -m "rag and slow" tests/rag/test_rag_evaluation.py`: **1 passed** (`7.90s`, real offline `all-MiniLM-L6-v2`)
- Frontend `node --test tests/api_helpers.test.mjs`: **4/4 pass**; `tsc --noEmit`: PASS; `vite build`: PASS (`index` main chunk `97.22 kB` / `30.40 kB` gzip)
- **Not executed (blocked/requires approval):** live Gemini API tests (needs approved key + budget), Playwright/browser E2E & axe-core on CI runner, k6/Locust load testing, multi-user isolation (out of scope for approved single-user token gate).

---

## 9. Coverage Report (`ci_coverage.xml`, `50850602079`)

- **Overall measured core backend:** **90.08% line** (`1335 / 1482`), **81.30% branch** (`400 / 492`) — exceeds `85%` CI gate.
- Lowest-coverage modules: `rag/embedding_manager.py` (61.40% line / 50.00% branch), `index_documents.py` (80.90% / 59.38%), `rag/document_loader.py` (80.60% / 80.00%), `rag/rag_generator.py` (84.72% / 66.67%).
- 100% line & branch: `config.py`, `services/rag_service.py`, `rag/prompt_template.py`, `rag/text_cleaner.py`, `rag/text_splitter.py`.

---

## 10. RAG Evaluation Results (`rag_eval_results.json`, `50850602079`)

Real `all-MiniLM-L6-v2` (dim `384`), `chunk_size=1000`, `chunk_overlap=200`, 7 PDFs / `27` chunks, `105` questions (`75` single-doc answerable, `15` unanswerable, `10` multi-doc, plus category breakdowns):

| Mode | Doc R@5 | Doc MRR | Page R@5 | Page MRR | Keyword R@5 | Unanswerable Returned Chunks | Latency P50 / P95 |
|---|---|---|---|---|---|---|---|
| Dense | `0.9867` | `0.9733` | `0.9467` | `0.8400` | `0.9658` | `15/15` (`8/15` top-1 sim < 0.35) | `9.75 ms` / `11.33 ms` |
| BM25 | `0.9467` | `0.9293` | `0.9333` | `0.8604` | `0.9521` | `13/15` | `0.50 ms` / `0.61 ms` |
| Hybrid (0.7/0.3 RRF) | `0.9867` | `0.9627` | `0.9600` | `0.8744` | `0.9658` | `15/15` | `11.33 ms` / `12.40 ms` |

*Note: Retrieval metrics are real MiniLM measurements; end-to-end LLM answer faithfulness/hallucination requires live Gemini evaluation with owner approval.*

---

## 11. GitHub Actions Job-Wise Results (`50850602079`)

| Job | Status | Duration | Notes |
|---|---|---|---|
| `secret-scan` | **PASS** | 6s | Gitleaks PR scan, `0` SARIF results |
| `frontend-quality-and-build` | **PASS** | 13s | `npm ci`, `npm audit --audit-level=high`, `node --test` 4/4, `tsc`, `vite build` |
| `backend-quality-and-tests` | **PASS** | 2m48s | `pip check`, Ruff, Mypy, Bandit, `unittest` 4/4, `pytest` 142/142 (`90.08%` line / `81.30%` branch), RAG eval |
| `dependency-audit` | **FAIL** (blocking) | 1m22s | `pip-audit`: 9 raw entries / 8 unique unfixed upstream advisories (`chromadb`, `orjson`) |
| `docker-build-verify` | **FAIL** (blocking) | 3m41s | Build PASS, Smoke test PASS, SBOM PASS, Trivy JSON PASS; Trivy CRITICAL/HIGH gate failed on 51 unfixed Debian + 4 unfixed `chromadb` + 1 `setuptools 70.3.0` |

---

## 12. Commit Hashes & Workflow Run Links

- `a6276fe` — baseline CI runs: [`50831537571`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50831537571) (`push`), [`50831551976`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50831551976) (`pull_request`)
- `bb1c1c1` — split deps + security floors + multi-stage Dockerfile + SHA-pinned CI: [`50840876220`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50840876220)
- `e9a3869` — `sqlite_master` readiness probe + `setuptools>=78.1.1` + ephemeral smoke token + `.gitleaksignore`: [`50848173217`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50848173217)
- `dfe8e9f` — 60s cold MiniLM load timeout in Docker smoke test + `trap cleanup EXIT`: [`50850602079`](https://github.com/sovan2006/AI-PDF-Chatbot/actions/runs/50850602079)

---

## 13. Unresolved Issues & Risks

1. **Unfixed `chromadb==1.5.9` CRITICAL/HIGH CVEs (4 unique)** and **`orjson==3.13.0` advisories (4 unique)** — no patched versions published on PyPI as of 2026-12-21; consider evaluating alternative embedded vector stores (e.g., Qdrant local / FAISS / SQLite-vec) or waiting for upstream patches.
2. **Unfixed Debian 13.8 OS vulnerabilities (51 HIGH)** — evaluate distroless/Chainguard/Alpine or patched Debian base image once upstream fixes ship.
3. **`setuptools@70.3.0` (`CVE-2025-47273`)** still detected by Trivy with no `FilePath` in the same layers as `setuptools 84.2.1` — inspect inside the built container (`find / -name '*setuptools*'`) when Docker is available.
4. **Live backend deployment (`BUG-001`)** remains unexecuted pending explicit owner approval (Netlify frontend currently calls unhosted `/api/*`).
5. **Live Gemini API evaluation** (faithfulness/hallucination/citation groundedness) not yet executed (requires key + budget approval).
6. **Frontend `katex` 4 low-severity advisories** (`GHSA-238p-pmpm-9mq7`) — requires breaking upgrade check.
7. **GitHub Actions Node 20 deprecation warnings** on SHA-pinned `v4`/`v2` actions (cosmetic runner warning; migrate to Node 24 action SHAs in a future maintenance PR).
8. **Single-user token gate (`DOCUMIND_API_TOKEN`)** is not multi-user auth/isolation; keep deployments restricted to authorized single-user/non-sensitive workloads.
9. **`torch (2.13.0+cpu)`** skipped by `pip-audit` (not hosted on PyPI).

---

## 14. Production Release Recommendation

**`BLOCKED FOR PRODUCTION`**

Required gates `dependency-audit` and `docker-build-verify` (Trivy CRITICAL/HIGH) remain strictly red due to unfixed upstream vulnerabilities (`chromadb==1.5.9`, `orjson==3.13.0`, Debian 13.8 OS) plus one `setuptools@70.3.0` metadata entry requiring path verification. Live backend deployment (`BUG-001`) and live Gemini evaluation also remain pending owner approval. PR #3 is ready for owner review — **do not merge or deploy without explicit approval and formal risk disposition.**
