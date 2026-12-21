# Backend Test Report

- **Pytest fast suite (`-m "not live and not slow and not performance"`):** **142 passed, 0 failed, 0 errors, 0 skipped** (`55.90s`)
- **JUnit XML:** `qa_reports/final_e2e/junit_results.xml`
- **README contract suite (`python -m unittest -v tests/test_documind_api.py`):** **4/4 OK**
- **Ruff (`pyproject.toml`):** **All checks passed!** (0 non-E501 lint/security/complexity errors)
- **Line coverage (`14_coverage_report.json`, stdlib `sys.settrace` + AST):**
  - Core backend (excl. `app.py`, `evaluation/`): **90.35%** (`1171/1296`)
  - Overall (incl. `app.py`, `evaluation/`): **83.51%** (`1241/1486`)
- **Branch coverage:** **BLOCKED** (`coverage.py` unavailable offline)
- **Mypy type checking:** **BLOCKED** (`mypy` unavailable offline)
- **Live Gemini contract test:** **SKIPPED** (requires approved `GOOGLE_API_KEY` and testing budget)
