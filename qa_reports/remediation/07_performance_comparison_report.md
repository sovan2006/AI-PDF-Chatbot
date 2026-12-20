# Performance Comparison Report

- **Chat `c1` mocked LLM:** `19.79 RPS` (`P50 49.46 ms`) → **`40.18 RPS`** (`P50 11.88 ms`)
- **Chat `c50` mocked LLM:** `21.84 RPS` → **`105.03 RPS`** (`errors: 0`)
- **BM25 scaling (P50):** 50c `2.03→0.33ms`, 200c `6.98→0.53ms`, 1000c `33.08→1.45ms`
- **Memory RSS:** `1347.98 MB` start → `1255.33 MB` end (requires >=2 GB RAM container, documented in `DEPLOYMENT.md` & `docker-compose.yml`).
- **Frontend Main Entry Chunk:** `965 kB` raw (`299 kB` gzip) → **`95.37 kB` raw (`29.80 kB` gzip)** (`-90.1%`).
