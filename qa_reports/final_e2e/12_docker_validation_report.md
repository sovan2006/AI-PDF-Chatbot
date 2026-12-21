# Docker Validation Report

- **Dockerfile static review:** Multi-check hardened (`python:3.11-slim`, non-root `appuser`, CPU-only PyTorch wheel, pre-cached `all-MiniLM-L6-v2`, `HEALTHCHECK`, single Uvicorn worker for embedded ChromaDB, `--timeout-graceful-shutdown 15`).
- **`docker-compose.yml` YAML validation:** **PASS** (`PyYAML safe_load`), persistent named volumes (`documind-uploads`, `documind-vectorstore`), `no-new-privileges:true`, `mem_limit: 2g`, `cpus: "1.0"`.
- **Actual `docker build` / container startup / Trivy scan:** **BLOCKED** (`docker` CLI and `trivy` are not installed on this host).
