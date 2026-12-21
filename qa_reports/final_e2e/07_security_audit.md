# Security Audit Report

## Executed Offline Scans
- **Git history secret scan (all commits):** `{"google_api_key": 0, "openai_key": 0, "github_pat": 0, "aws_access_key": 0, "private_key": 0}`
- **Tracked working-tree secret scan:** `0` hits
- **Tracked `.env` files:** `0`
- **Compiled frontend JS bundle scan:** `0` hits
- **Ruff security rules (`S`) + AST static check:** **PASS (0 findings)**

## OWASP Highlights Verified
- **Auth & Access Control:** `DOCUMIND_API_TOKEN` (constant-time `hmac.compare_digest`, fail-closed `503` in production) gates all data endpoints. *(Note: owner-approved single-user demo model — not multi-user per-tenant isolation.)*
- **CORS & Headers:** Explicit trusted origins required in production (`*` stripped), `allow_credentials=False`, `nosniff`, `DENY`, `no-referrer`, `Permissions-Policy`, production HSTS.
- **Upload & Path Traversal:** Shared `services/filename.py` rejects encoded control chars, HTML/Windows-unsafe punctuation, reserved names, `>200` chars; symlink & SHA-256 hash checks prevent overwrite/escape; `MAX_PDF=25 MiB` enforced at API and `DocumentService`.
- **Prompt Injection Defense-in-Depth:** XML `<untrusted_document_context>` fence with tag escaping, separate Gemini `system_instruction`, secret/HTML/URL/citation output sanitization (`NEW-006`).
- **Rate Limiting & DoS:** Sliding-window per-IP limiter (`429` + `Retry-After`) + `BoundedSemaphore(8)` on chat + `60s`/`120s` frontend timeouts.
- **Logging & Privacy:** SHA-256 8-char hash of question only; zero plaintext prompts or API keys logged or returned.

## Blocked External Security Tools
- `bandit`, `semgrep`, `gitleaks`, `trivy`, `pip-audit`, `npm audit` (no network/registry), `OWASP ZAP`, `garak`, `promptfoo`: **BLOCKED** offline. Run via `.github/workflows/ci.yml` on GitHub Actions.
