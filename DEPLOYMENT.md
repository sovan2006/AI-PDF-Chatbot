# DocuMind AI — Deployment & Operations Guide

> **Note:** This guide prepares **Docker Compose + Netlify** deployment configurations only. No live production infrastructure has been modified.

## 1. Why the Live Netlify Frontend Currently Shows 404 / API Offline
Netlify only hosts the static React bundle built from `frontend/dist`. Because `netlify.toml` comments out the `/api/*` proxy and `VITE_API_BASE_URL` was unset during the Netlify build, browser requests hit `https://documind-ai-sovan.netlify.app/api/...` where:
- `GET /api/documents` and `GET /api/knowledge-base/stats` return `304` cached `index.html`.
- `POST /api/documents/upload` returns `404` HTML (static SPA fallback rejects `POST`).

## 2. Resource & Hosting Estimates
Based on the local QA baseline (Apple M1, Python 3.11.15, full ML stack imported):
| Resource | Minimum | Recommended | Notes |
|---|---|---|---|
| **RAM** | 1.5 GB | **2.0–4.0 GB** | Local ML process RSS starts around **0.94–1.35 GB** depending on loaded models/caches; 512 MB tiers will OOM. Measure under your target corpus before finalizing tier sizing. |
| **CPU** | 1 vCPU | **2 vCPU** | Single Uvicorn worker required for embedded ChromaDB. |
| **Persistent Disk** | 5 GB | **10–20 GB** | Stores `/app/uploads` (PDFs) and `/app/vectorstore` (ChromaDB SQLite + HNSW). |
| **Typical Cost** | ~\$5–\$10/mo | ~\$15–\$25/mo | Small Docker VPS (e.g., Hetzner/DO/Fly/Railway 2 GB RAM + volume) + Gemini pay-as-you-go API. |

## 3. Railway Backend Deployment

The repository includes `railway.toml` and the existing production `Dockerfile`. Railway should build the Docker image, run the FastAPI service with one Uvicorn worker, and use `/api/health` for health checks.

1. In Railway, create a project and deploy this repository.
2. Set these variables in the Railway service:
   ```text
   DOCUMIND_ENV=production
   GOOGLE_API_KEY=<Gemini API key>
   DOCUMIND_API_TOKEN=<32+ byte random token>
   DOCUMIND_ORIGINS=https://documind-ai-sovan.netlify.app
   DOCUMIND_UPLOAD_DIR=/app/uploads
   DOCUMIND_VECTORSTORE_DIR=/app/vectorstore
   HF_HUB_OFFLINE=1
   TRANSFORMERS_OFFLINE=1
   DOCUMIND_CHUNK_SIZE=1000
   DOCUMIND_CHUNK_OVERLAP=200
   DOCUMIND_SCORE_THRESHOLD=0.35
   DOCUMIND_LLM_MODEL=gemini-3.1-flash-lite
   DOCUMIND_LLM_TIMEOUT_S=30
   DOCUMIND_LLM_MAX_RETRIES=2
   DOCUMIND_BLOCK_PDF_JS=false
   ```
3. Add one Railway Volume mounted at `/app/uploads` and one at `/app/vectorstore`. Do not configure the mounts under Docker Compose paths; Railway volumes are managed in the Railway service settings.
4. Add a public HTTPS domain in Railway. The backend base URL must have no trailing slash and no `/api` suffix.
5. Redeploy after variables and volumes are configured.
6. Verify:
   ```bash
   curl -fsS https://<railway-domain>/api/health
   curl -fsS https://<railway-domain>/api/ready
   curl -fsS -H "Authorization: Bearer <API token>" \
     https://<railway-domain>/api/documents
   ```

The `/api/ready` endpoint returns `503` until the Gemini key, access token, upload directory and vector store are all ready. `/api/health` is intentionally lightweight and must respond even before document dependencies are loaded.

## 4. Local / VPS Deployment via Docker Compose
1. Copy `.env.example` to `.env` and populate:
   - `GOOGLE_API_KEY=<real Gemini key>`
   - `DOCUMIND_ENV=production`
   - `DOCUMIND_API_TOKEN=<32+ byte random secret>` (`python -c "import secrets; print(secrets.token_urlsafe(32))"`)
   - `DOCUMIND_ORIGINS=https://documind-ai-sovan.netlify.app`
2. Build and start behind HTTPS (Caddy, Nginx, Cloudflare Tunnel, or platform TLS):
   ```bash
   docker compose build
   docker compose up -d
   ```
3. Verify health & readiness:
   ```bash
   curl -fsS http://127.0.0.1:8000/api/health
   curl -fsS http://127.0.0.1:8000/api/ready
   ```
4. Test authenticated access:
   ```bash
   curl -fsS -H "Authorization: Bearer $DOCUMIND_API_TOKEN" http://127.0.0.1:8000/api/documents
   ```

## 5. Connecting the Netlify Frontend
**Recommended: Direct HTTPS `VITE_API_BASE_URL` (avoids Netlify's 26-second proxy timeout and large upload limits):**
1. In Netlify Site Settings → Environment Variables, set:
   ```
   VITE_API_BASE_URL=https://<railway-domain>
   ```
2. Trigger a fresh production build/deploy (Vite bakes `VITE_*` variables at build time).
3. Ensure backend `DOCUMIND_ORIGINS` matches `https://documind-ai-sovan.netlify.app` exactly (no trailing slash).
4. Open the app, click **Unlock workspace** (or Settings → API Access), and enter `DOCUMIND_API_TOKEN`.

*(Alternative: uncomment `/api/*` proxy in `netlify.toml` only if all uploads & LLM replies finish in < 26 seconds.)*

## 6. Backup, Restore & Rollback
- **Backup volumes:** snapshot or `tar` both `documind-uploads` and `documind-vectorstore` consistently while the container is stopped (`docker compose stop`).
- **Code rollback:** revert Git branch/image tag and run `docker compose up -d --no-build` against the previous image digest.
- **Frontend rollback:** restore the previous Netlify deploy permalink from the Netlify Deploys tab.

## 7. Post-Deploy Smoke Test Checklist
- [ ] `GET /api/health` returns `200 {"status":"online"}`
- [ ] `GET /api/ready` returns `200 {"status":"ready"}`
- [ ] `GET /api/documents` without token returns `401`
- [ ] Upload a non-sensitive sample PDF → `200` `status: "indexed"`
- [ ] Ask a grounded question → answer + clickable `[Source N]` citation opens PDF reader
- [ ] Ask an off-topic question → grounded abstention (`"I could not find the answer..."`)
- [ ] Delete the sample PDF (`DELETE /api/documents/{id}`) → removed from list & reader
- [ ] Confirm browser console has zero 404/CORS errors

## 8. Container Build & Known Upstream Security Blockers
Measured from CI run `50850602079` (`fix/end-to-end-production-readiness`, commit `dfe8e9f`):
- **Multi-stage Docker image (`documind-api:ci`):** `635,276,528` bytes (`635 MB` compressed / `2.81 GB` unpacked), non-root `appuser`, read-only source ownership, pre-cached `all-MiniLM-L6-v2` (offline mode at runtime), cold first authenticated load `3.81 s`, CycloneDX 1.6 SBOM (`282` components).
- **Split dependencies:** `Dockerfile` installs `constraints.txt` + `requirements.txt` only (CPU-only `torch==2.13.0`). `streamlit`, `GitPython`, `pillow`, and `langgraph-sdk` are excluded from the FastAPI image.
- **Unresolved release blockers (must NOT be suppressed without owner risk acceptance):**
  - `pip-audit`: `9` entries (`8` unique advisories) across `chromadb==1.5.9` and `orjson==3.13.0` — all have empty `fix_versions` on PyPI. `torch (2.13.0+cpu)` is skipped by `pip-audit` (not hosted on PyPI).
  - Trivy Debian 13.8 OS: `51` unfixed `HIGH`, `0` `CRITICAL`, `0` fixed after `apt-get upgrade -y`.
  - Trivy Python packages: `4` unfixed `chromadb 1.5.9` (`2 CRITICAL`, `2 HIGH`) + `1` `setuptools 70.3.0` (`HIGH`, `CVE-2025-47273`, fixed in `78.1.1`; `setuptools 84.2.1` is installed in both `/usr/local/...` and `/opt/venv/...`, while Trivy still detects two `setuptools@70.3.0` records without `FilePath` requiring container path inspection).
  - Frontend `npm audit`: `0` high/critical, `4` low severity (`katex` `GHSA-238p-pmpm-9mq7`, breaking fix via `rehype-katex@1.2.0`).
  - Live deployment (`BUG-001`) and live Gemini API evaluation remain unexecuted pending explicit owner approval.

See [qa_reports/devsecops/final_devsecops_report.md](qa_reports/devsecops/final_devsecops_report.md) for full details and advisory IDs.
