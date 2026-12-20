# Root Cause Analysis Report

Top systemic causes addressed:
1. **Deployment/Config split (`BUG-001`, `BUG-004`, `BUG-013`, `BUG-014`):** Frontend built without `VITE_API_BASE_URL`, commented `/api/*` proxy, no backend deployed, and divergent chunking/hash logic across CLI, API, and Streamlit.
2. **Missing security boundaries (`BUG-002`, `BUG-008`, `BUG-009`, `BUG-010`, `BUG-015`, `BUG-023`, `BUG-024`):** No auth gate, raw HTML interpolation in Streamlit, unquoted multipart control chars, unfenced untrusted PDF context, plaintext PII logging, missing rate limits/delete/headers.
3. **RAG pipeline gaps (`BUG-003`, `BUG-006`, `BUG-007`, `BUG-017`, `BUG-018`, `BUG-019`, `BUG-020`):** ST 3.x API mismatch, dropped `score_threshold`, ASCII-only BM25 regex, unbatched Chroma upserts, early `break` on oversized chunks, exact-ID drowning.
4. **Scalability & A11y (`BUG-011`, `BUG-012`, `BUG-025`, `BUG-028`):** Global lock held across LLM HTTP calls, O(N) BM25 rebuild per query, hardcoded light-mode `<pre>` in dark mode, unsplit 965 kB JS entry.
