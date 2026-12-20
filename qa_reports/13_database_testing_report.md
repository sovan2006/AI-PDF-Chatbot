# Database & Vector Store Testing Report (ChromaDB 1.5.9)

All 11 real `chromadb.PersistentClient` database tests executed: insert, metadata round-trip, restart persistence, upsert idempotency, source filtering, concurrent R/W (8 threads, 24 ops), corrupted SQLite clean error, batch size probe, save-before-dedup overwrite, partial write orphan, basename collision, L2 metric check.

**Confirmed Defects:** BUG-005 (save-before-dedup overwrite), BUG-014 (`index_documents.py` missing `file_hash`), BUG-017 (empty metadata crash + unbatched upsert), BUG-018 (filename collision + L2 metric unmigrated).
