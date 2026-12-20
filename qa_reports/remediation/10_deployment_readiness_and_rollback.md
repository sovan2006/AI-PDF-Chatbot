# Deployment Readiness & Rollback Report

See [DEPLOYMENT.md](../../DEPLOYMENT.md), [Dockerfile](../../Dockerfile), [docker-compose.yml](../../docker-compose.yml), and [.github/workflows/ci.yml](../../.github/workflows/ci.yml).

- **Rollback:** `git checkout main` (local untouched baseline commit) or revert container image tag and redeploy prior Netlify deploy permalink.
- **Approval Required Before Go-Live:** Backend VPS deployment, live Netlify `VITE_API_BASE_URL` update, live Gemini smoke/eval run, and CI CVE scans (`pip-audit`/`npm audit`/`trivy`).
