# Frontend Test Report

- **Unit tests (`node --test frontend/tests/api_helpers.test.mjs`):** **4/4 PASS** (`187ms`)
  - SessionStorage API token lifecycle & `Authorization` header generation
  - HTTP status-to-message mapping (`401`, `404`, `413`, `429`, `502`, custom detail, `ApiError`)
  - Strict external Markdown URL allowlist (`https:`, `http:`, `mailto:` allowed; `javascript:`, `data:text/html` blocked)
  - Client filename validation parity with `services/filename.py`
- **TypeScript (`tsc --noEmit`):** **0 errors**
- **Production build (`vite build`):** **PASS** (`526ms`), main entry chunk `index-B_XvN4lu.js` = `97.19 kB` raw (`30.39 kB` gzip); lazy `Reader-BxmVPHA8.js` = `450.33 kB` (`135.96 kB` gzip); `pdf.worker.min-*.mjs` = `1,271.91 kB`
- **Compiled bundle audit:** `0` secret hits, `0` hardcoded `127.0.0.1:8000`, `0` `credentials: "include"`
- **Vitest / React Testing Library / Playwright component & E2E tests:** **BLOCKED** (not installed offline; `chrome_devtools` MCP unavailable after restart)
