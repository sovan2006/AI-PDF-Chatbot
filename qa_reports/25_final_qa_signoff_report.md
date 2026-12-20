# Final QA Sign-Off Report

## Executive Dashboard
| Metric | Value |
|---|---:|
| Total test cases designed | **318** |
| Total applicable | **311** |
| Total executed | **260** |
| Passed | **233** |
| Failed | **27** |
| Blocked | **33** |
| Not Run | **18** |
| Not Applicable | **7** |
| Pass rate (Passed / Executed) | **89.62%** |
| Execution coverage (Executed / Applicable) | **83.6%** |
| Automation coverage (Automated / Applicable) | **81.99%** |
| Backend line coverage (non-UI) | **84.99%** |
| Overall line coverage (incl. `app.py`/`evaluation`) | **70.64%** |
| Branch coverage | **BLOCKED (`coverage.py` missing)** |
| Defects (P0 / P1 / P2 / P3) | **2 / 10 / 16 / 5** (Total: 33) |
| **Release Decision** | **NO-GO** |

## What Works
- Local FastAPI REST contract, Pydantic validation, Range byte serving, SHA-256 duplicate protection (in API layer), path traversal stripping, symlink blocking, exception redaction.
- Frontend TypeScript strict check (`0` errors), Vite production build, core light/dark UI contrast (`5.17:1–17.85:1`).
- Offline `all-MiniLM-L6-v2` Dense retrieval achieves **98.67%** doc Recall@5 and **96.00%** page Recall@5 on the 75 single-doc evaluation subset.

## Release Blockers
1. Deploy & wire hosted FastAPI backend to Netlify + configure `DOCUMIND_ORIGINS` (`BUG-001`, `BUG-004`).
2. Add authentication/authorization/rate-limiting/per-user isolation (`BUG-002`, `BUG-023`).
3. Fix P1 defects: `BUG-003`, `BUG-005`, `BUG-006`, `BUG-007`, `BUG-008`, `BUG-009`, `BUG-010`, `BUG-011`, `BUG-012`.
4. Complete blocked live Gemini eval, SCA (`pip-audit`/`npm audit`/`trivy`), Docker build, and Playwright E2E/a11y runs.
