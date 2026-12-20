# RAG & LLM Evaluation Report (After Remediation)

## Chunk-Size Controlled Experiment (Hybrid @ `score_threshold=0.35`, Real MiniLM)
| Config | Chunks | Index (s) | Doc R@5 | MRR | Page R@5 | Abstained |
|---|---:|---:|---:|---:|---:|---:|
| `500_50` | 31 | 0.581 | 88.00% | 0.8711 | 85.33% | 8/15 |
| `800_150` | 27 | 0.281 | 88.00% | 0.8711 | 85.33% | 8/15 |
| `1000_200` | 27 | 0.305 | 88.00% | 0.8711 | 85.33% | 8/15 |

## Retrieval Comparison (1000/200, 105-Q Dataset)
| Mode | Doc R@5 | MRR | Page R@5 | KW Rec@5 | Abstained | P50 ms |
|---|---:|---:|---:|---:|---:|---:|
| `dense_t0` | 98.67% | 0.9733 | 94.67% | 96.58% | 0/15 | 7.21 |
| `dense_t035` | 84.00% | 0.8400 | 77.33% | 80.82% | 8/15 | 6.96 |
| `bm25` | 94.67% | 0.9293 | 93.33% | 95.21% | 2/15 | 0.21 |
| `hybrid_t0` | 98.67% | 0.9627 | 96.00% | 96.58% | 0/15 | 8.06 |
| `hybrid_t035` | 88.00% | 0.8711 | 85.33% | 88.36% | 8/15 | 8.2 |
| `hybrid_t040` | 78.67% | 0.7800 | 77.33% | 78.77% | 9/15 | 7.79 |

**Key Trade-Off:** `score_threshold=0.35` eliminates 8/15 (53.3%) unanswerable/off-topic queries before LLM invocation, but drops Hybrid Doc R@5 from **98.67% → 88.00%** because short/multilingual queries produce MiniLM cosine similarities between 0.25 and 0.34. Tuning `DOCUMIND_SCORE_THRESHOLD` (now env-configurable!) alongside a reranker is recommended once live Gemini evaluation is approved.
**Live Gemini LLM Evaluation:** Still **BLOCKED / NOT RUN** (no approved live API key/budget).
