# RAG Evaluation Report (105 Labeled Questions)

Real offline `all-MiniLM-L6-v2` (384-d) + ChromaDB 1.5.9 + `rank-bm25` 0.2.2 across 7 synthetic PDFs (31 chunks, indexed in 0.585s). Single-doc answerable subset: 75 questions; Multi-doc: 10; Unanswerable: 10; Adversarial (`none`): 5.

| Mode | Doc H@1 | Doc R@5 | Doc MRR | Doc NDCG@5 | Page H@1 | Page R@5 | Page MRR | KW Rec@5 | Latency P50/P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **DENSE** | 97.33% | 98.67% | 0.9800 | 0.9817 | 77.33% | 96.00% | 0.8600 | 95.21% | 8.03 / 9.23 ms |
| **BM25** | 90.67% | 94.67% | 0.9204 | 0.9269 | 80.00% | 92.00% | 0.8456 | 91.78% | 2.4 / 2.48 ms |
| **HYBRID** | 90.67% | 96.00% | 0.9278 | 0.9359 | 77.33% | 94.67% | 0.8504 | 93.38% | 11.41 / 12.53 ms |

## Key Findings
- **BUG-006 (Threshold Ignored):** 15/15 `source_document='none'` queries returned 5 chunks (8/15 had `top1_similarity < 0.35`).
- **BUG-007 (Multilingual BM25 Collapse):** BM25 multilingual Page Hit@5 = **28.57%** vs Dense **71.43%** -> Hybrid dragged to **57.14%**.
- **BUG-020 (RRF Exact-ID Drowning):** Confirmed on 120-page PDF with deterministic embeddings.
- **BUG-003:** Required a local `get_sentence_embedding_dimension()` adapter on ST 3.4.1.
