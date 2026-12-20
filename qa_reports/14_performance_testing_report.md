# Performance & Load Testing Report

**Environment:** Apple M1, 8 cores, 8 GB RAM, Python 3.11.15, TestClient in-process (deterministic embeddings + mocked 0-ms LLM, real FastAPI + ChromaDB + PyPDF + BM25).
**Memory RSS:** Start `712.03 MB` -> End `198.8 MB` | Python peak `17.31 MB`.

## Upload Timings
- `research_transformer.pdf` (6p, 9 chunks, 6215 B): **57.75 ms**
- `cloud_security_policy.pdf` (5p, 6 chunks, 5103 B): **43.59 ms**
- `large_multi_page_120p.pdf` (120p, 360 chunks, 116394 B): **1749.23 ms**

## Concurrency — `GET /api/health`
| Users | Requests | Errors | RPS | P50 ms | P95 ms | P99 ms |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 10 | 0 | 648.96 | 1.39 | 1.76 | 1.76 |
| 5 | 25 | 0 | 751.31 | 0.23 | 3.53 | 4.34 |
| 10 | 40 | 0 | 726.92 | 0.0 | 4.7 | 7.52 |
| 25 | 50 | 0 | 718.55 | 0.0 | 0.98 | 6.62 |
| 50 | 50 | 0 | 787.41 | 0.0 | 1.27 | 6.38 |

## Concurrency — `POST /api/chat` (Mocked LLM)
| Users | Requests | Errors | RPS | P50 ms | P95 ms | P99 ms |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 10 | 0 | 19.79 | 49.46 | 53.31 | 53.31 |
| 5 | 25 | 0 | 18.32 | 49.29 | 69.14 | 91.23 |
| 10 | 30 | 0 | 21.58 | 44.81 | 51.65 | 130.59 |
| 25 | 30 | 0 | 21.36 | 44.85 | 92.67 | 95.02 |
| 50 | 30 | 0 | 21.84 | 44.32 | 94.75 | 134.23 |

## BM25 Full-Collection Rebuild Scaling
- **50 chunks:** P50 `2.03 ms` / P95 `2.45 ms`
- **200 chunks:** P50 `6.98 ms` / P95 `7.29 ms`
- **1000 chunks:** P50 `33.08 ms` / P95 `36.29 ms`

**Key Bottlenecks:** Global `RLock` caps throughput at ~27-29 RPS (BUG-011); O(N) BM25 rebuild on every query (BUG-025); ML stack baseline RSS > 512 MB (OOM risk on free PaaS containers).
