# Architecture Audit — DocuMind AI

```mermaid
flowchart TD
    U["Browser / User"] --> FE["React 19 + TS + Vite 8 (Netlify static)"]
    FE -->|Authorization: Bearer / X-API-Key| API["FastAPI REST API (documind_api.py)"]
    API --> MW["Security Headers + Sliding-Window Rate Limiter"]
    MW --> VAL["Shared Filename Validation (services/filename.py)"]
    API -->|Upload / Delete| DS["DocumentService (atomic staging + SHA-256)"]
    DS --> PDF["pypdf PdfReader (rag/document_loader.py)"]
    PDF --> CLN["NFKC Text Cleaner + Recursive Splitter (1000/200)"]
    CLN --> EMB["SentenceTransformers all-MiniLM-L6-v2 (384-dim)"]
    EMB --> VS["VectorStoreManager (thread-locked ChromaDB)"]
    DS --> DISK[("Persistent uploads/")]
    VS --> VDISK[("Persistent vectorstore/chroma.sqlite3")]
    API -->|Chat (store_lock snapshot only)| RS["RAGService (hashed query logging)"]
    RS --> DENSE["Dense Retriever (cosine similarity)"]
    RS --> BM25["Multilingual Cached BM25 Retriever"]
    VS --> DENSE
    VS --> BM25
    DENSE --> RRF["HybridRetriever (weighted RRF + exact-ID boost)"]
    BM25 --> RRF
    RRF --> CTX["ContextBuilder (6000-char budget)"]
    CTX --> PT["RAGPromptTemplate (<untrusted_document_context> fence)"]
    PT --> LLM["LLMManager (thread-safe usage/cost + retry/backoff)"]
    LLM --> GEM["Google Gemini API"]
    GEM --> SAN["sanitize_output_and_citations (secrets + HTML + citations)"]
    SAN --> API
    API -->|Range 206 PDF / JSON| FE
```

## Newly Identified & Fixed Architectural Gaps (Beyond `cea9944`)
1. **`services/filename.py` (`NEW-001`):** `DocumentService` previously bypassed FastAPI's `validate_filename`, allowing `<img src=x onerror=alert(1)>.pdf` when called directly (e.g., Streamlit). Fixed with a single zero-dependency stdlib validator shared by both layers.
2. **`rag/document_loader.py` (`NEW-002`):** Eliminated sunset `langchain_community.document_loaders.PyPDFLoader` dependency/warning by calling `pypdf.PdfReader` directly, adding explicit password-protected & scanned/image-only PDF detection.
3. **`index_documents.py` (`NEW-003`):** CLI re-indexing deleted `VECTORSTORE_DIRECTORY` *before* generating embeddings — risking total KB loss on error. Fixed with staging build + atomic swap + rollback.
4. **`rag/vector_store.py` (`NEW-004`):** Guarded `collection.query`, `collection.get`, and `collection.count` with `self._lock` so concurrent reads and writes never race inside ChromaDB `PersistentClient`.
5. **`services/llm_manager.py` (`NEW-005`):** Replaced shared-singleton `self.last_usage` with `threading.local()`, added lock-protected cumulative token & optional USD cost summary, `resource_exhausted` retry, non-retryable auth error classification, and safe `ValueError` handling for safety-blocked Gemini candidates.
6. **`rag/rag_generator.py` (`NEW-006`):** Expanded output sanitization to redact active `GOOGLE_API_KEY`/`DOCUMIND_API_TOKEN` values verbatim, `Bearer`, `ghp_`, `AKIA`, PEM blocks, `<script>`, `javascript:` links, and comma-separated `[Source 1, 99]` citations.
7. **`documind_api.py` (`NEW-007`):** Upgraded `/api/ready` to verify read-only `chroma.sqlite3` health without cold-loading ML models, and surfaced safe user-facing `ValueError` messages for scanned/password-protected PDFs.
8. **`frontend/src/*` (`NEW-008`):** Added inline `/api/auth/verify` error feedback inside Unlock modal, React-tracked `hasToken`, `60s`/`120s` `AbortController` timeouts, `downloadPdf` error wrapping, `isSafeExternalUrl` anchor guard, index-aligned failed-upload retention, client filename checks, and specific `401`/`404` Reader errors.
9. **`.github/workflows/ci.yml` + `pyproject.toml` (`NEW-009`):** Fixed missing `--ignore E501` that would have failed CI's Ruff step, silenced `pytest-asyncio` deprecation warning, added `node --test`, `--cov-fail-under=85`, and `/api/ready` smoke check.
10. **Docs & report metrics (`NEW-010`):** Fixed stale `README.md` claims (500/50 chunking, "no built-in auth", "logs plaintext questions", missing endpoints) and stale BM25/coverage figures in `qa_reports/remediation/`.
