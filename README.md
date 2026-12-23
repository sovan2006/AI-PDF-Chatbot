# DocuMind AI v2

A modular AI-powered document knowledge assistant being built
with secure document management, workspace isolation and a
planned Retrieval-Augmented Generation pipeline.

Developed by Sovan Barik.

## Current Features

- FastAPI REST API
- PostgreSQL and pgvector infrastructure
- Alembic database migrations
- Auth0 authentication
- Workspace management and role-based access control
- Secure PDF upload and validation
- Local and S3-compatible storage adapters
- Document search, listing and metadata APIs
- Integrity-verified document downloads
- Recoverable document deletion
- Offline storage reconciliation
- Automated testing and GitHub Actions CI

## Technology Stack

| Layer | Technology |
|---|---|
| Language | Python 3.12 |
| API | FastAPI, Uvicorn |
| Database | PostgreSQL, pgvector |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| Authentication | Auth0, JWT, OAuth2 |
| Storage | Local filesystem, S3 |
| PDF Validation | pypdf |
| Testing | Pytest, pytest-cov |
| Code Quality | Ruff |
| Infrastructure | Docker Compose |
| CI | GitHub Actions |

## Getting Started

Create local environment files from the provided examples.
Configure strong database passwords, matching database URLs
and your Auth0 application settings before startup.

Do not commit .env files.

### Infrastructure

    docker compose up -d --wait postgres

### Backend

    cd backend
    python3.12 -m venv .venv
    source .venv/bin/activate
    python -m pip install -e ".[dev]"
    alembic upgrade head
    python -m uvicorn app.main:app --reload

### API Documentation

- Swagger UI: http://127.0.0.1:8000/docs
- OpenAPI: http://127.0.0.1:8000/openapi.json
- Health: http://127.0.0.1:8000/api/v1/health
- Readiness: http://127.0.0.1:8000/api/v1/ready

### Tests

    DOCUMIND_RUN_DB_TESTS=1 python -m pytest \
      -q --cov=app --cov-fail-under=85 --tb=no

    ruff check .
    ruff format --check .

## Architecture Documentation

See [Phase 3 Document Management](docs/phase-3-document-management.md).

## Development Roadmap

- [x] Phase 0 — Engineering foundation
- [x] Phase 1 — PostgreSQL infrastructure
- [x] Phase 2 — Authentication and workspace authorization
- [x] Phase 3 — Document management
- [ ] Phase 4 — Background ingestion and document extraction
- [ ] Phase 5 — Embeddings and vector retrieval
- [ ] Phase 6 — Advanced RAG and LLM orchestration
- [ ] Phase 7 — React frontend
- [ ] Phase 8 — Evaluation and security hardening
- [ ] Phase 9 — Production deployment

## Project Status

Under active development. Production deployment and the
end-to-end RAG experience are not yet available.
