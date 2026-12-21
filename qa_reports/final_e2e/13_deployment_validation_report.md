# Deployment Validation Report

- **Live Netlify Frontend (`https://documind-ai-sovan.netlify.app`):** **Unchanged (awaiting explicit owner approval to deploy backend + set `VITE_API_BASE_URL`).**
- **Root cause verified earlier:** `netlify.toml` comments out `/api/*` redirect and `VITE_API_BASE_URL` was unset during Netlify build, causing `304` HTML on `GET /api/*` and `404` HTML on `POST /api/documents/upload`.
- **Measured hosting sizing:** Full ML process RSS starts around `0.94–1.35 GB` (recommend **2–4 GB RAM**, 1–2 vCPU, 10–20 GB persistent volume, single worker, HTTPS reverse proxy).
- **CI/CD (`.github/workflows/ci.yml`):** Valid YAML; updated to read `pyproject.toml` (fixes missing `--ignore E501`), run `unittest`, `pytest --cov-branch --cov-fail-under=85`, `node --test tests/api_helpers.test.mjs`, `tsc --noEmit`, `vite build`, Gitleaks, Trivy, and Docker `/api/health` + `/api/ready` smoke check. **No auto-production deploy enabled.**
