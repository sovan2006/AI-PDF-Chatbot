# Code Quality Report

- **Python Production LOC:** 5110 | **Frontend `src/` LOC:** 791
- **Ruff 0.14.4 Findings:** 55 (`20 E501`, `20 W292`, `5 C901`, `3 B905`, `3 SIM105`, `1 B008`, `1 PERF401`, `1 SIM108`, `1 W293`)
- **Highest Complexity Functions:** `rag/retriever.py:retrieve` (CC=21), `documind_api.py:process_pdf` (CC=17), `rag/context_builder.py:build_context` (CC=15), `rag/bm25_retriever.py:retrieve` (CC=14), `rag/hybrid_retriever.py:retrieve` (CC=14)
- **Duplicate Constants:** `config.py` defines `TOP_K`, `HYBRID_CANDIDATE_K`, `RRF_K` twice.
- **Tools Not Installed Offline:** `pylint`, `mypy`, `radon`, `vulture`, `eslint`, `prettier`.
