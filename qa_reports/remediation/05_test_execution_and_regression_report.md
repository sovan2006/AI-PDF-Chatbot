# Test Execution & Regression Report

- **Fast pytest suite (`not live and not slow`):** `125` executed | `0` failures | `0` errors | `0` skipped | `28.46s`
- **README `unittest` command:** `4/4 OK` in `0.036s`
- **Frontend `tsc --noEmit` & `vite build`:** PASS (`index-CthICYQB.js`: 95.37 kB raw / 29.80 kB gzip)
- **Ruff (non-E501):** `0` errors across all 21 Python production files
- **YAML (`docker-compose.yml`, `.github/workflows/ci.yml`):** Valid
- **Remaining Blocked/Not Run:** Live Gemini LLM eval, `pip-audit`, `npm audit`, `trivy`, `bandit`, `semgrep`, `gitleaks`, `mypy`, `coverage.py`, `docker build`, Playwright (Chromium/Firefox/WebKit + axe-core), `k6`/`locust`.
