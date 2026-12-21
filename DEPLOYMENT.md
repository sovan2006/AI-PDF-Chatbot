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

## 4. Connecting the Netlify Frontend (After Explicit Approval)
**Recommended: Direct HTTPS `VITE_API_BASE_URL` (avoids Netlify's 26-second proxy timeout and large upload limits):**
1. In Netlify Site Settings → Environment Variables, set:
   ```
   VITE_API_BASE_URL=https://your-https-api.example.com
   ```
2. Trigger a fresh production build/deploy (Vite bakes `VITE_*` variables at build time).
3. Ensure backend `DOCUMIND_ORIGINS` matches `https://documind-ai-sovan.netlify.app` exactly (no trailing slash).
4. Open the app, click **Unlock workspace** (or Settings → API Access), and enter `DOCUMIND_API_TOKEN`.

*(Alternative: uncomment `/api/*` proxy in `netlify.toml` only if all uploads & LLM replies finish in < 26 seconds.)*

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
