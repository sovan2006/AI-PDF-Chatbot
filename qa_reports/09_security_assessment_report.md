# Security & Privacy Assessment Report

**Scope:** Authorized isolated local environment + read-only repo/MCP inspection. No exploits executed against production.

- **BUG-002 [P0]** `documind_api.py:115-224` — Zero authentication, authorization, or per-user isolation on all API endpoints (OWASP API1:2023 (BOLA), API2:2023 (Broken Auth), LLM10:2025 (Unbounded Consumption).)
- **BUG-004 [P1]** `documind_api.py:20-28` — Default CORS DOCUMIND_ORIGINS excludes live Netlify production origin (Pairing allow_credentials=True with '*' would also fail in browsers.)
- **BUG-008 [P1]** `documind_api.py:165` — URL-encoded control characters bypass upload filename validation (Potential header/log injection or parser confusion downstream.)
- **BUG-009 [P1]** `app.py:180-195` — Unescaped PDF filename XSS vector in Streamlit UI (OWASP A03:2021 / XSS.)
- **BUG-010 [P1]** `rag/prompt_template.py:1-82` — Indirect prompt injection instructions pass verbatim into LLM prompt (OWASP LLM01:2025 (Prompt Injection).)
- **BUG-015 [P2]** `services/rag_service.py:213` — User questions (potential PII) logged in plaintext to stdout (Sensitive data leakage in container/log aggregator logs.)
- **BUG-023 [P2]** `documind_api.py:139-224` — No rate limiting, no delete endpoint, and embedded PDF /JS preserved verbatim (OWASP API4:2023 (Unrestricted Resource Consumption).)
- **BUG-024 [P2]** `documind_api.py:29-37` — Missing HTTP security headers on API responses (OWASP A05:2021 (Security Misconfiguration).)
- **BUG-026 [P2]** `Dockerfile:1-19; requirements.txt; requirements-api.txt` — Dockerfile lacks HEALTHCHECK, non-root USER, model pre-cache, and CPU-only torch (Running container as root increases blast radius of compromise.)

## OWASP Mapping
- **API1/API2:2023:** BUG-002 (no auth/IDOR)
- **API4:2023:** BUG-011, BUG-023 (no rate limit, global lock DoS)
- **A03:2021 XSS:** BUG-009 (Streamlit unsafe HTML)
- **A05:2021 Misconfig:** BUG-004, BUG-024, BUG-026
- **LLM01:2025 Prompt Injection:** BUG-006, BUG-010
- **LLM02/Privacy:** BUG-015 (plaintext PII logging)

## Blocked Security Scans
`pip-audit`, `npm audit`, `bandit`, `semgrep`, `gitleaks`, `trivy`, `OWASP ZAP`, `garak`, `promptfoo` — unavailable offline or no network/git history.
