# DocuMind AI — Master Test Plan

**Date:** 2026-12-20 | **Repository:** https://github.com/sovan2006/AI-PDF-Chatbot | **Release Decision:** **NO-GO**

## Scope & Verified Stack
- **Backend:** Python 3.11.15 (repo `.python-version`: `3.11.12`), FastAPI, Uvicorn, Pydantic, LangChain (`langchain-community` sunset warning), PyPDF, Sentence-Transformers (`all-MiniLM-L6-v2`, 384-d), ChromaDB 1.5.9, `rank-bm25` 0.2.2, Google GenAI SDK (`gemini-3.1-flash-lite`)
- **Legacy UI:** Streamlit (`app.py`)
- **Frontend:** React 19, TypeScript, Vite 8.4.4, Tailwind CSS v4, PDF.js 6.5.438, React Markdown, KaTeX, Highlight.js, Motion, Lucide
- **Hosting/Packaging:** Netlify (frontend static host `documind-ai-sovan.netlify.app`), Dockerfile (backend — NOT deployed)
- **CI/CD:** None present in repository (draft provided at `qa_reports/ci-testing-workflow.yml`)

## Environment & Constraints
- **Host:** Apple M1, 8 cores, 8 GB RAM, 18 GB free disk, macOS arm64
- **Isolated Env:** `scratch/qa-venv` (Python 3.11.15 + offline `rank-bm25 0.2.2` + offline `ruff 0.14.4`), `scratch/frontend-qa` (`npm ci --offline`)
- **Offline / Safety Boundaries:** Zero production code mutated; zero live Gemini API calls (no approved key/budget); outbound network blocked in sandbox; Docker, Playwright, Locust/k6, Bandit, Semgrep, pip-audit, Gitleaks, Trivy, ZAP, Mypy, coverage.py unavailable offline.

## Quality Targets vs Measured Results
| Gate | Target | Measured | Status |
|---|---|---|---|
| Unresolved P0 defects | 0 | **2** | FAIL |
| Unresolved P1 defects | 0 | **10** | FAIL |
| Overall applicable pass rate | >= 95% | **89.62%** (233/260 executed) | FAIL |
| Backend line coverage (non-UI) | >= 85% | **84.99%** (overall incl. `app.py`/`evaluation`: 70.64%) | FAIL |
| Branch coverage | >= 80% | Not measured (`coverage.py` unavailable) | BLOCKED |
| Hybrid Retrieval Doc Recall@5 | >= 85% | **96.00%** | PASS |
| RAG Faithfulness / Hallucination / Answer Correctness | >=95% / <=5% / >=90% | Not measured (live Gemini unavailable) | BLOCKED |
