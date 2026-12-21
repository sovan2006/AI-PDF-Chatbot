# Performance & Scalability Report

> Mocked LLM + deterministic embeddings; real FastAPI, ChromaDB, `pypdf`, and cached BM25. Host: Apple M1, 8 cores, 8 GB RAM.

| Scenario | RPS | P50 (ms) | P95 (ms) | P99 (ms) | Error Rate |
|---|---:|---:|---:|---:|---:|
| Health `c1` | 346.53 | 2.6 | 3.97 | 3.97 | 0.0% |
| Health `c50` | 308.9 | 0.0 | 5.33 | 26.88 | 0.0% |
| Chat `c1` (mocked LLM) | 47.49 | 12.07 | 100.59 | 100.59 | 0.0% |
| Chat `c50` (mocked LLM) | 97.44 | 0.0 | 49.08 | 70.99 | 0.0% |
| Spike (`50w`, `100` reqs) | 102.53 | 0.0 | 34.26 | 48.31 | 0.0% |
| Endurance (`100` seq reqs) | 57.45 | 15.38 | 23.62 | 40.16 | 0.0% |

- **Memory:** RSS start `529.89 MB`, endurance delta `-50.81 MB`, Python peak `11.95 MB` (no leak observed; full ML process with MiniLM loaded starts ~`0.94–1.35 GB` RSS).
- **120-page PDF upload/indexing:** `1535.89 ms` (`120` pages, `120` chunks).
- **BM25 1,000-chunk scaling:** cold rebuild `94.12 ms`, warm cached P50 **`0.82 ms`** (`40.3x` faster than `33.08 ms` baseline).
- **Live load tools (`k6`, `locust`) & live Gemini latency:** **BLOCKED** (unavailable offline / no live API key).
