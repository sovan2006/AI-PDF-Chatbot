# DocuMind AI v2

**Ask questions about a PDF and check the answer against the original page.**

[Open DocuMind AI](https://documind-ai.sovan2006.workers.dev/) · [Workspace settings](https://documind-ai.sovan2006.workers.dev/app/settings) · [Local demo](#try-the-demo) · [Developer setup](#local-development-setup) · [Evaluation](#rag-evaluation-results)

Built by [Sovan Barik](https://github.com/sovan2006). The hosted workspace may require sign-in.

## How it works

1. **Add a PDF.** Background workers extract text, use OCR for scanned pages and index passages with their page numbers.
2. **Ask a question.** DocuMind combines keyword and vector search across eligible documents in your workspace. The evaluation includes English, Bengali and Hindi questions.
3. **Check the evidence.** Follow a citation to the source passage in the PDF reader. When the evidence is insufficient, DocuMind can decline to answer.

## Try the demo

Use Node.js 22 and pnpm 10 to explore the interface without a database, model download or Auth0 account.

```bash
git clone https://github.com/sovan2006/AI-PDF-Chatbot.git
cd AI-PDF-Chatbot/frontend
pnpm install --frozen-lockfile
VITE_DOCUMIND_MODE=demo pnpm dev
```

Open the URL printed by Vite and ask **What is the difference between supervised and unsupervised learning?** Check the two citations on pages 4 and 7 of the sample PDF.

The demo uses synthetic examples. PDFs added in demo mode are previewed locally and disappear on reload. To ask questions about your own files, use the [connected setup](#local-development-setup).

## System Architecture

```mermaid
flowchart LR
    UI["React + TypeScript SPA (Vite, :5173)"] -->|"Auth0 PKCE (in-memory JWT)"| Auth0["Auth0 Identity Provider"]
    UI -->|"HTTPS / REST + Bearer JWT"| API["FastAPI Backend (:8001)"]
    API -->|"JWKS verification"| Auth0
    API -->|"SQLAlchemy / psycopg3"| DB["PostgreSQL 16 + pgvector (:5433)"]
    API -->|"Local or S3-compatible"| Storage["Object Storage"]
    API -->|"Query embeddings (CPU, offline)"| Emb["intfloat/multilingual-e5-small"]
    API -->|"Bounded slot HTTP /completion"| LLM["llama.cpp server (Qwen3-4B, :8089)"]
    Ingest["Ingestion Worker (app.workers.cli)"] --> DB
    Ingest --> Storage
    Ingest --> OCR["Poppler + Tesseract (eng/ben/hin)"]
    EmbWorker["Embedding Worker (app.maintenance.embedding_worker)"] --> DB
    EmbWorker --> Emb
```

### Technology Stack

| Layer | Technology |
|---|---|
| Backend API | Python 3.12, FastAPI, Uvicorn, Pydantic v2, Pydantic Settings |
| Database | PostgreSQL 16, pgvector (`1.0.0`), SQLAlchemy 2, psycopg 3, Alembic |
| Auth | Auth0 Universal Login, OAuth2/PKCE, RS256 JWT via PyJWT + JWKS |
| Document Processing | pypdf, Poppler (`pdftoppm`), Tesseract OCR (`eng`, `ben`, `hin`) |
| Storage | Local filesystem (`O_NOFOLLOW`, fsync'd hardlink commits) and S3-compatible (`boto3`) |
| Embeddings | Local `intfloat/multilingual-e5-small` (384 dimensions, offline-capable) |
| Generation | Local `llama.cpp` (`llama-server`) with `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` |
| Frontend | React 19, TypeScript 5.7, Vite 8, Tailwind CSS 4, TanStack Query 5, Zod 4, pdfjs-dist, react-markdown |
| Testing & Quality | Pytest + pytest-cov, Ruff, Vitest + Testing Library, Playwright, Gitleaks |
| Infrastructure | Docker Compose, GitHub Actions CI |

## RAG Pipeline

```mermaid
flowchart TD
    Upload["POST /documents (PDF validated, SHA-256 stored)"] --> Job["IngestionJob queued"]
    Job --> Extract["Extraction + OCR fallback (bounded CPU/timeout)"]
    Extract --> Norm["Normalization + page offset tracking"]
    Norm --> Chunk["DocumentChunk persistence"]
    Chunk --> EmbJob["EmbeddingJob queued (per profile)"]
    EmbJob --> Vec["multilingual-e5-small (384-d) -> pgvector"]
    Query["POST /conversations/{id}/turns"] --> Auth["JWT + Workspace RBAC + idempotency replay check"]
    Auth --> Slot["Bounded retrieval_slots (1) + generation_slots (1)"]
    Slot --> Hybrid["Dense (pgvector cosine) + Sparse (PostgreSQL FTS)"]
    Hybrid --> Fuse["RRF fusion + workspace/document eligibility filter"]
    Fuse --> Budget["EvidenceEngine: dedup, cap, compact JSON, dynamic trim"]
    Budget --> Select["llama.cpp SELECT + VERIFY (loopback :8089)"]
    Select --> Persist["Persist turn + ConversationTurnSource registry"]
```

- Exact `pgvector` cosine distance is used (`0.360 ms` measured on the current 44-vector local dataset with 100% recall), so ANN indexes (HNSW/IVFFlat) are intentionally deferred until corpus size warrants them.
- `DOCUMIND_RETRIEVAL_SPARSE_MATCH_MODE` defaults to `strict` in code and `.env.example`. Set `filtered_or` explicitly in development `.env` to enable multilingual stopword-filtered OR matching with deduplication and 64-term truncation logging (`sparse_lexical_terms_truncated`).

## Database Relationships

Application tables use the `documind` schema. Run `alembic current` from `backend/` to check the installed migration.

```mermaid
erDiagram
    users ||--o{ workspace_members : "belongs"
    workspaces ||--o{ workspace_members : "has"
    workspaces ||--o{ documents : "owns"
    workspaces ||--o{ conversations : "scopes"
    documents ||--o{ ingestion_jobs : "tracked by"
    documents ||--o{ document_pages : "contains"
    documents ||--o{ document_chunks : "split into"
    document_chunks ||--o{ document_chunk_embeddings : "embedded as"
    embedding_profiles ||--o{ document_chunk_embeddings : "defines"
    document_chunks ||--o{ embedding_jobs : "queued for"
    conversations ||--o{ conversation_turns : "contains"
    conversation_turns ||--o{ conversation_turn_sources : "cites"
    documents ||--o{ conversation_turn_sources : "referenced by"
```

## API Endpoints

Core routes exposed by `app.main:app` are listed below. See `/openapi.json` for the running server’s full specification.

| Methods | Path | Purpose |
|---|---|---|
| `GET` | `/` | Root service metadata |
| `GET` | `/api/v1/health` | Liveness probe |
| `GET` | `/api/v1/ready` | Application readiness probe |
| `GET` | `/api/v1/ready/details` | Sanitized enum-only component diagnostics (`no-store`; `404` in `production`) |
| `POST` | `/api/v1/auth/bootstrap` | Provision/bootstrap authenticated user record |
| `GET` | `/api/v1/auth/me` | Authenticated user profile |
| `GET` | `/api/v1/auth/session` | Current session summary |
| `POST, GET` | `/api/v1/workspaces` | Create or list workspaces |
| `GET, PATCH` | `/api/v1/workspaces/{workspace_id}` | Read or rename workspace |
| `GET` | `/api/v1/workspaces/{workspace_id}/members` | List workspace members |
| `PUT, DELETE` | `/api/v1/workspaces/{workspace_id}/members/{member_id}` | Add/update or remove member |
| `POST, GET` | `/api/v1/workspaces/{workspace_id}/documents` | Upload or list/search/filter/sort documents |
| `GET, DELETE` | `/api/v1/workspaces/{workspace_id}/documents/{document_id}` | Inspect or delete document |
| `GET` | `/api/v1/workspaces/{workspace_id}/documents/{document_id}/download` | Integrity-verified PDF download |
| `GET` | `/api/v1/workspaces/{workspace_id}/documents/{document_id}/processing` | Stage & contiguous-coverage processing status |
| `POST` | `/api/v1/workspaces/{workspace_id}/retrieval/search` | Hybrid retrieval search |
| `POST` | `/api/v1/workspaces/{workspace_id}/generation/answer` | Grounded single-turn generation |
| `POST, GET` | `/api/v1/workspaces/{workspace_id}/conversations` | Create or list conversations (cursor-paginated) |
| `GET, PATCH, DELETE` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}` | Read, rename, or delete conversation |
| `GET, POST` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/turns` | Keyset-paginated history or idempotent turn submission |
| `GET` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/turns/{turn_id}` | Fetch single conversation turn |

Interactive docs: `http://127.0.0.1:8001/docs` (local dev).

## Local Development Setup

### Standard Ports

| Service | Address |
|---|---|
| Frontend (Vite) | `http://127.0.0.1:5173` |
| Backend (FastAPI) | `http://127.0.0.1:8001` |
| PostgreSQL + pgvector | `127.0.0.1:5433` |
| llama.cpp (`llama-server`) | `http://127.0.0.1:8089` |

### Configure the connected workspace

Start in the repository root. The helper script targets macOS on Apple Silicon. Install Docker Compose, Python 3.12, Node.js 22 and pnpm 10. For scanned documents, install Poppler and Tesseract with the English, Bengali and Hindi language packs.

On a fresh checkout, create local configuration files. Keep these files out of Git.

```bash
cp -n .env.example .env
cp -n backend/.env.example backend/.env
cp -n frontend/.env.example frontend/.env.local
```

| File | Configure before starting |
| --- | --- |
| [Root](.env.example) | Choose PostgreSQL admin, application and migration passwords before creating the database volume. |
| [Backend](backend/.env.example) | Match the two database URLs to the application and migration passwords. Set Auth0 issuer, audience, JWKS URL and client ID, enable `DOCUMIND_AUTH_ENABLED` and allow the frontend origin in CORS. |
| [Frontend](frontend/.env.example) | Set connected mode, API origin and public Auth0 settings. Follow the [callback setup](frontend/README.md#connect-to-fastapi). |

For PDF chat, prepare the [embedding model](docs/embedding-pipeline.md) and [generation runtime](docs/phase-7-generation.md). Set `DOCUMIND_EMBEDDING_ENABLED`, `DOCUMIND_RETRIEVAL_ENABLED` and `DOCUMIND_GENERATION_ENABLED` to `true` in `backend/.env`. If the server binary or GGUF file lives outside the [script defaults](scripts/dev.sh), export `DOCUMIND_LLAMA_BIN` and `DOCUMIND_LLAMA_MODEL` in your shell.

### Install dependencies and migrate

The following commands keep the virtual environment outside iCloud-synced folders and return to the repository root after each step.

```bash
python3.12 -m venv ~/.local/share/documind-ai/venvs/backend
source ~/.local/share/documind-ai/venvs/backend/bin/activate
python -m pip install -e "./backend[dev,embeddings]"
(cd frontend && pnpm install --frozen-lockfile)
docker compose up -d --wait postgres
(cd backend && alembic upgrade head && alembic check)
```

### Starting, Stopping & Checking Services

Use [`scripts/dev.sh`](scripts/dev.sh):

```bash
./scripts/dev.sh start         # Start PostgreSQL, llama-server (:8089), FastAPI (:8001), Vite (:5173)
./scripts/dev.sh status        # Check PIDs and HTTP health/readiness endpoints
./scripts/dev.sh worker-once   # Process 1 ingestion job, then 1 embedding job sequentially (8 GB RAM safe)
./scripts/dev.sh worker-watch  # Start background ingestion and embedding workers
./scripts/dev.sh stop          # Stop app services and workers (keeps PostgreSQL running)
```

Logs and PID files live under `~/.local/share/documind-ai/logs/` and `~/.local/share/documind-ai/run/`.

## Worker Operation

The API enqueues `IngestionJob` records on upload but does not spawn background workers inside the web process. On 8 GB unified-memory Macs, run workers sequentially or with bounded polling:

- **One-shot ingestion**: `python -m app.workers.cli --once` (exits `0` on `idle`/`succeeded`, `1` on failures)
- **Continuous ingestion**: `python -m app.workers.cli --continuous --poll-seconds 2`
- **One-shot embedding**: `python -m app.maintenance.embedding_worker --all-workspaces` (exits `1` on `failed`/`lease_lost`)
- **Continuous embedding**: `python -m app.maintenance.embedding_worker --all-workspaces --watch --poll-seconds 3`
- **Storage reconciliation (dry-run)**: `python -m app.maintenance.reconcile --limit 100`

## Security Architecture

- **Authentication**: Auth0 RS256 JWT validation with strict issuer, audience, signature, expiration, `sub` string-type check, and JWKS error classification (`503` on provider/JWKS outage vs `401` on invalid token/unknown `kid`).
- **Frontend token isolation**: Auth0 tokens stay in memory; query caches clear on `user.sub` change; `sessionStorage` stores only the non-sensitive workspace ID keyed by subject; API responses are validated with Zod; untrusted Markdown renders via `react-markdown` with `skipHtml`.
- **Authorization & tenant isolation**: Every workspace, document, retrieval, generation, and conversation route enforces membership/RBAC on the backend. Cross-workspace IDs fail closed.
- **Storage hardening**: Local storage uses `O_RDONLY | O_NOFOLLOW` and parent-directory `fsync` after atomic hardlink commit; S3 streaming wraps read errors into `StorageError`; uploads validate PDFs and enforce size/checksum checks.
- **Concurrency & idempotency**: Separate `retrieval_slots` and `generation_slots` (`BoundedSemaphore(1)` each). `POST /turns` replays completed requests (`200`), detects payload conflicts (`409`), protects active processing turns (`409`), and pre-checks runtime capacity (`503` + `Retry-After: 1`) without poisoning `client_request_id`.
- **Readiness & logs**: `/api/v1/ready/details` returns sanitized component enums only (`Cache-Control: no-store`, `404` in `production`). Error logs emit exception class names and codes without secrets, JWTs, or document text.
- **Prompt-injection defenses**: Retrieved document content is isolated as untrusted data inside structured JSON; `EvidenceEngine` uses two-stage `SELECT` + `VERIFY` with source-offset validation and abstains when evidence is insufficient.

## Testing Strategy & Verified Results

```bash
# Backend (unit + PostgreSQL integration + >=85% coverage gate)
cd backend
DOCUMIND_RUN_DB_TESTS=1 python -m pytest -q --cov=app --cov-fail-under=85 --tb=short
ruff check . && ruff format --check .
alembic current && alembic check

# Live end-to-end backend HTTP pipeline (requires running Postgres + llama.cpp + e5-small)
DOCUMIND_RUN_DB_TESTS=1 DOCUMIND_RUN_EMBEDDING_TESTS=1 DOCUMIND_RUN_GENERATION_TESTS=1 \
  python -m pytest tests/test_conversation_http_e2e_live.py -v -s

# Frontend (from backend/)
cd ../frontend
pnpm typecheck
pnpm test
pnpm build
pnpm test:e2e
```

### Historical local results

These measurements describe a previous development run. Check the latest CI run for the current branch.

- **Backend full suite** (`DOCUMIND_RUN_DB_TESTS=1 pytest -q --cov=app --cov-fail-under=85 --tb=short`): `2357 passed, 136 skipped in 84.77s` (`95.13%` total coverage, threshold `85%`).
- **Backend live HTTP E2E** (`test_conversation_http_e2e_live.py`): `1 passed in 14.14s` (`HTTP RAG latency: 6.15s`; verified storage, extraction, normalization, 2 chunks, 384-d embeddings, pgvector, 401 auth gate, grounded answer, citation registry, exact page-2 span, idempotent replay, abstention, history, rename, delete, cleanup).
- **Backend targeted sparse/lexical tests** (after reconciling `test_lexical_term_limit`): `25 passed in 0.84s`, Ruff clean (`275` files formatted).
- **Backend migrations**: `alembic current` = `f14b8c620ad3 (head)`, `alembic check` = `No new upgrade operations detected.`
- **Frontend**: `tsc --noEmit` passed; Vitest `9/9` files (`44/44` tests) passed in `1.73s`; Vite build passed in `371ms` with zero chunk-size warnings (`index` chunk `81.83 kB` / `23.79 kB` gzip); Playwright demo E2E `2 passed (5.1s)`; live `http://127.0.0.1:5173` Playwright check recorded `0` console errors, `0` page errors, `0` failed requests, no desktop/mobile horizontal overflow, and working light/dark toggle.
- **Secret scan (Gitleaks 8.30.1)**: `no leaks found` across active source directories (`backend/app`, `backend/tests`, `frontend/src`, `scripts`, `evaluation/run_rag_eval.py`, `.github`).

## RAG Evaluation Results

These historical results describe a small test set. They do not predict accuracy on arbitrary PDFs.

Measured via [`evaluation/run_rag_eval.py`](evaluation/run_rag_eval.py) on an isolated, auto-cleaned 7-document multilingual synthetic workspace (English, Bengali, Hindi, prompt-injection decoy, and unanswerable query) using live PostgreSQL + `multilingual-e5-small` + `Qwen3-4B-Instruct-2507-Q4_K_M.gguf`:

| Metric | `strict` mode | `filtered_or` mode |
|---|---|---|
| Sparse candidates | `0` on `8/8` queries | `1–2` on `7/7` relevant/injection (`0` on unanswerable) |
| Recall@5 | `1.0` | `1.0` |
| Precision@5 | — | `0.2` (1 relevant doc / top 5) |
| MRR | `1.0` | `1.0` |
| nDCG@5 | `1.0` | `1.0` |
| Mean retrieval latency | `21.7 ms` | `22.0 ms` (steady state; `493.7 ms` with first load) |
| Citation correctness | — | `6/6` |
| Groundedness | — | `6/6` |
| Factual match (EN / BN / HI) | — | `4/4` EN, `1/1` BN, `1/1` HI |
| Abstention correctness | — | `2/2` (prompt injection + unanswerable) |
| Mean generation latency | — | `7020.0 ms` |

## Troubleshooting

- **Python import stalls / `dataless` files on macOS**: iCloud Drive Desktop sync evicts files under `~/Desktop/`. Keep the virtualenv at `~/.local/share/documind-ai/venvs/backend` and set `PYTHONPYCACHEPREFIX=~/.cache/documind/pycache`. Inspect evicted files with `find . -flags +dataless`.
- **Broken Homebrew Node 25 (`libsimdjson.29.dylib` missing)**: Use nvm Node 22 (`frontend/.mise.toml`). `scripts/dev.sh` auto-selects `~/.nvm/versions/node/v22.23.4/bin/node`. This Homebrew issue also prevents `chrome_devtools` MCP from launching until Node is upgraded/reinstalled.
- **Bengali/Hindi OCR missing**: Ensure `eng.traineddata`, `ben.traineddata`, and `hin.traineddata` exist in `DOCUMIND_OCR_TESSDATA_DIR` (e.g., `~/.local/share/documind/tessdata`).
- **`/api/v1/ready/details` shows `generation: "unavailable"`**: Verify `llama-server` is running on `127.0.0.1:8089` and `DOCUMIND_GENERATION_ENABLED=true`.
- **Document stuck in `queued` or `processing`**: Confirm ingestion and embedding workers are running (`./scripts/dev.sh worker-watch` or repeated `worker-once`).

## Deployment Instructions

Do not deploy with local development flags unchanged. For production:

1. **PostgreSQL + pgvector**: Provision managed PostgreSQL 16 with the `vector` extension (`infrastructure/postgres/init/01-extensions.sql`), TLS required, least-privilege `documind_app` and `documind_migrator` roles, automated backups, and run `alembic upgrade head` in a release step.
2. **Object storage**: Switch `DOCUMIND_STORAGE_BACKEND=s3` with a private bucket, SSE encryption, IAM role credentials (never static keys in git), and strict lifecycle policies.
3. **Backend API & workers**: Run `app.main:app` behind HTTPS reverse proxy with `DOCUMIND_ENVIRONMENT=production`, explicit `DOCUMIND_CORS_ORIGINS` (HTTPS frontend origin only), Auth0 production issuer/audience/JWKS, and dedicated ingestion/embedding worker processes. Note: upload/download/delete routes currently gate local execution to `development`/`testing` — complete production S3/authorization readiness review before enabling production mutations.
4. **Model runtime**: Host `llama-server` on an internal private network (never exposed publicly), protected by network policy and/or API key authentication.
5. **Frontend hosting**: Build `frontend/dist` with `VITE_DOCUMIND_MODE=connected`, HTTPS `VITE_API_BASE_URL`, and production Auth0 SPA settings; configure Auth0 Allowed Callback URLs, Allowed Logout URLs, and Allowed Web Origins to match the deployed HTTPS origin.

## Known Limitations

- **Historical Gitleaks findings**: `gitleaks git` flags 3 legacy commits from 2026-12-20/21 in deleted pre-v2 paths (`.github/workflows/ci.yml` and `tests/fixtures/pdf_factory.py`). Active working source directories have zero leaks. Do not rewrite shared Git history without explicit approval.
- **Manual Auth0 browser walkthrough**: Live backend HTTP E2E passed with isolated synthetic identities, and live frontend landing/theme/responsive checks passed via Playwright. Interactive browser login through Auth0 Universal Login requires a user-completed session.
- **Local storage route gating**: `documents.py` intentionally gates upload/download/delete endpoints to `{"development", "testing"}` environments until production S3 deployment verification is complete.
- **`worker-once` batching**: `./scripts/dev.sh worker-once` runs 1 ingestion pass and 1 single-chunk embedding pass per invocation; multi-chunk PDFs require repeated invocations or `worker-watch`.
- **Frontend `oxfmt` config**: `frontend/` has no `.oxfmtrc.json`, so `oxfmt --check` flags 21 Figma-derived files against default double-quote/semicolon rules; formatting check is omitted from CI until a matching config is added.
- **`llama-server` loopback warning**: Local `llama-server` runs without an API key and permissive CORS while bound strictly to loopback `127.0.0.1:8089`.
- **Vector index scaling**: Exact pgvector scan is optimal at the current dataset scale; revisit HNSW indexing once embedding counts grow substantially.

## Documentation Index

- [Frontend guide](frontend/README.md)

- [Phase 2 Authentication](docs/phase-2-authentication.md)
- [Phase 3 Document Management](docs/phase-3-document-management.md)
- [Phase 4 Ingestion Verification](docs/phase-4-ingestion-verification.md)
- [Phase 5 Embedding Pipeline](docs/embedding-pipeline.md)
- [Phase 6 Retrieval](docs/phase-6-retrieval.md)
- [Phase 7 Generation](docs/phase-7-generation.md)
- [Phase 8 Conversations](docs/phase-8-conversations.md)
