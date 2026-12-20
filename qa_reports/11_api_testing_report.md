# API Testing Report

Discovered routes via OpenAPI (`/openapi.json`): `GET /api/health`, `GET /api/documents`, `GET /api/knowledge-base/stats`, `POST /api/documents/upload`, `GET/HEAD /api/documents/{key}/file`, `POST /api/chat`.

All 20 comprehensive API tests + 4 baseline contract tests executed. Key defects: **BUG-001** (live 404/304), **BUG-002** (no auth), **BUG-004** (CORS excludes Netlify), **BUG-008** (`%0A` filename bypass), **BUG-011** (global RLock blocking), **BUG-016** (shallow health), **BUG-024** (missing security headers), **BUG-030** (duplicate HEAD operation ID).
