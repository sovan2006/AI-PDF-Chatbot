# Retrieval Comparison Report (Dense vs BM25 vs Hybrid)

| Mode | Doc H@1 | Doc R@5 | Doc MRR | Doc NDCG@5 | Page H@1 | Page R@5 | Page MRR | KW Rec@5 | Latency P50/P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **DENSE** | 97.33% | 98.67% | 0.9800 | 0.9817 | 77.33% | 96.00% | 0.8600 | 95.21% | 8.03 / 9.23 ms |
| **BM25** | 90.67% | 94.67% | 0.9204 | 0.9269 | 80.00% | 92.00% | 0.8456 | 91.78% | 2.4 / 2.48 ms |
| **HYBRID** | 90.67% | 96.00% | 0.9278 | 0.9359 | 77.33% | 94.67% | 0.8504 | 93.38% | 11.41 / 12.53 ms |

**Conclusion:** On this 105-question corpus, **Dense (`all-MiniLM-L6-v2`) outperformed Hybrid overall** (`98.67%` vs `96.00%` doc Recall@5, `0.9800` vs `0.9278` MRR). **BM25** outperformed Dense on exact-term `adversarial` (`100%` vs `80%`) and `Page Hit@1` (`80.0%` vs `77.33%`), and ran **3.3x faster** (`2.40 ms` vs `8.03 ms` P50). Fixing BUG-007 (Unicode BM25 tokenizer) and BUG-006 (`score_threshold` gating) is required before Hybrid reliably surpasses Dense.
