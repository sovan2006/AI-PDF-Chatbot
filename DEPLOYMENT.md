# DocuMind AI — Deployment & Operations Guide

> **Note:** This guide prepares **Docker Compose + Netlify** deployment configurations only. No live production infrastructure has been modified.

## 1. Root Cause and Current Production Evidence
The frontend is a static Netlify build. `frontend/src/api.ts` constructs API requests as `${VITE_API_BASE_URL}/api/...`; if the variable is blank, they go to the frontend's own origin. `netlify.toml` has no API rewrite, only the SPA fallback, so those requests do not reach FastAPI. The deployment audit recorded `POST /api/documents/upload` returning a Netlify 404 and GET requests receiving the SPA fallback. The fix now requires a public HTTPS API origin for every production Vite build and validates it is an origin (not a duplicated `/api` path).

During the current investigation, `documind-ai-sovan.netlify.app` failed DNS resolution from this environment (`ERR_NAME_NOT_RESOLVED` in browser navigation; `curl: (6) Could not resolve host`). Thus the previously reported HTTP 404 could not be freshly reproduced, and no live browser/API workflow could be run. The repository has Docker instructions but no configured backend host/service URL; the GitHub deployments API returned no deployments. Netlify site settings and any externally-created backend could not be inspected from this repository session. Production remains blocked until the domain resolves and an HTTPS backend is deployed/configured.

## 2. Resource & Hosting Estimates
Based on the local QA baseline (Apple M1, Python 3.11.15, full ML stack imported):
| Resource | Minimum | Recommended | Notes |
|---|---|---|---|
| **RAM** | 1.5 GB | **2.0–4.0 GB** | Local ML process RSS starts around **0.94–1.35 GB** depending on loaded models/caches; 512 MB tiers will OOM. Measure under your target corpus before finalizing tier sizing. |
| **CPU** | 1 vCPU | **2 vCPU** | Single Uvicorn worker required for embedded ChromaDB. |
| **Persistent Disk** | 5 GB | **10–20 GB** | Stores `/app/uploads` (PDFs) and `/app/vectorstore` (ChromaDB SQLite + HNSW). |
| **Typical Cost** | ~\$5–\$10/mo | ~\$15–\$25/mo | Small Docker VPS (e.g., Hetzner/DO/Fly/Railway 2 GB RAM + volume) + Gemini pay-as-you-go API. |

## 3. Local / VPS Deployment via Docker Compose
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

## 4. Deploying the Backend and Connecting Netlify
Use the existing Docker image on a host that supports a persistent volume and the assigned `$PORT`. Do not deploy the FastAPI service on Netlify's static hosting. Select a service with at least 2 GiB RAM and a persistent volume for both uploads and ChromaDB; the Dockerfile pre-caches the embedding model and runs one Uvicorn worker for ChromaDB write safety. Do not use an ephemeral filesystem for production documents.

Set these backend environment variables through the hosting provider's secret/configuration UI:

```text
GOOGLE_API_KEY=<server-side Gemini key>
DOCUMIND_ENV=production
DOCUMIND_API_TOKEN=<long random private access token>
DOCUMIND_ORIGINS=https://documind-ai-sovan.netlify.app
DOCUMIND_UPLOAD_DIR=/app/uploads
DOCUMIND_VECTORSTORE_DIR=/app/vectorstore
```

Attach persistent storage at `/app/uploads` and `/app/vectorstore`. The container starts with `uvicorn documind_api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1`; configure the platform health check to `GET /api/health`. Verify `GET /api/ready` returns 200 before connecting the frontend. The backend must be publicly reachable over HTTPS.

**Connect the Netlify frontend directly to that HTTPS backend origin** (no Netlify reverse proxy; a proxy is unsuitable for the 250 MiB batch limit and long-running indexing):
1. In Netlify Site Settings → Environment Variables, set the production build variable:
   ```
   VITE_API_BASE_URL=https://<your-backend-host>
   ```
   Use the origin only: HTTPS scheme and host, no `/api`, path, query, credentials, or trailing path. Production builds now fail with a configuration error when this value is missing or invalid.
2. Ensure backend `DOCUMIND_ORIGINS` exactly matches `https://documind-ai-sovan.netlify.app`.
3. Trigger a fresh Netlify production build after the frontend domain resolves and the API is healthy. `VITE_API_BASE_URL` is build-time configuration; changing it does not update an already-published bundle.
4. Open the app and enter the backend `DOCUMIND_API_TOKEN` when prompted.

The code changes and this deployment guide do not create or start a hosting resource or trigger a production deployment. Host credentials, service URL, persistent disk, provider billing choice, and production secrets must be supplied/configured by the owner.

## 5. Backup, Restore & Rollback
- **Backup volumes:** snapshot or `tar` both `documind-uploads` and `documind-vectorstore` consistently while the container is stopped (`docker compose stop`).
- **Code rollback:** revert Git branch/image tag and run `docker compose up -d --no-build` against the previous image digest.
- **Frontend rollback:** restore the previous Netlify deploy permalink from the Netlify Deploys tab.

## 6. Post-Deploy Smoke Test Checklist
- [ ] `GET /api/health` returns `200 {"status":"online"}`
- [ ] `GET /api/ready` returns `200 {"status":"ready"}`
- [ ] `GET /api/documents` without token returns `401`
- [ ] Upload a non-sensitive sample PDF → `200` `status: "indexed"`
- [ ] Ask a grounded question → answer + clickable `[Source N]` citation opens PDF reader
- [ ] Ask an off-topic question → grounded abstention (`"I could not find the answer..."`)
- [ ] Delete the sample PDF (`DELETE /api/documents/{id}`) → removed from list & reader
- [ ] Confirm browser console has zero 404/CORS errors

## 7. Container Build & Known Upstream Security Blockers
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
