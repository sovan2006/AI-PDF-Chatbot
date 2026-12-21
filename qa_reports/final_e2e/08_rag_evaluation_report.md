# RAG Evaluation Report (Validation + Strictly Disjoint Held-Out)

- **Embedding Model:** `all-MiniLM-L6-v2` (offline real weights, 384-dim)
- **Datasets:** `105`-question validation set (`ai_eval_dataset.json`) + `25`-question held-out test set (`held_out_eval_dataset.json`, strictly disjoint)
- **API Contract Note:** Default `SCORE_THRESHOLD` remains `0.35` in `config.py` to preserve the untouched `tests/test_documind_api.py` contract; **recommended production env override is `DOCUMIND_SCORE_THRESHOLD=0.25`** based on the sweep below.

## Threshold Sweep (105-Q Validation, Hybrid `0.7/0.3`)
| Threshold | Doc R@5 | Page R@5 | MRR (Doc) | NDCG@5 | Abstention | P50 Latency |
|---|---:|---:|---:|---:|---:|---:|
| `0.00` | 98.67% | 96.00% | 0.9627 | 0.9686 | 0/15 (0.0%) | 7.96 ms |
| `0.15` | 98.67% | 94.67% | 0.9700 | 0.9742 | 1/15 (6.7%) | 7.99 ms |
| `0.20` | 100.00% | 96.00% | 0.9756 | 0.9817 | 2/15 (13.3%) | 7.84 ms |
| `0.25` | 96.00% | 93.33% | 0.9444 | 0.9484 | 6/15 (40.0%) | 7.87 ms |
| `0.30` | 93.33% | 89.33% | 0.9244 | 0.9267 | 6/15 (40.0%) | 7.71 ms |
| `0.35` | 88.00% | 85.33% | 0.8711 | 0.8733 | 8/15 (53.3%) | 7.87 ms |
| `0.40` | 78.67% | 77.33% | 0.7800 | 0.7817 | 9/15 (60.0%) | 8.45 ms |

## Strictly Disjoint Held-Out Comparison (25-Q Test Set)
| Configuration | Doc R@5 | Page R@5 | MRR (Doc) | Abstention | P50 Latency |
|---|---:|---:|---:|---:|---:|
| `dense_t0` | 100.00% | 100.00% | 0.9773 | 0/3 | 6.96 ms |
| `dense_t025` | 95.45% | 95.45% | 0.9318 | 2/3 | 6.49 ms |
| `dense_t035` | 77.27% | 72.73% | 0.7727 | 2/3 | 6.57 ms |
| `bm25` | 100.00% | 95.45% | 0.9773 | 2/3 | 0.22 ms |
| `hybrid_t0` | 100.00% | 95.45% | 1.0000 | 0/3 | 7.03 ms |
| `hybrid_t025` | 95.45% | 95.45% | 0.9545 | 2/3 | 6.86 ms |
| `hybrid_t035` | 81.82% | 81.82% | 0.8182 | 2/3 | 6.81 ms |

## Chunk Size Experiment (105-Q Validation, Hybrid `t=0.0`)
| Chunk / Overlap | Chunks | Doc R@5 | Page R@5 | MRR (Doc) |
|---|---:|---:|---:|---:|
| `500/100` | 31 | 98.67% | 97.33% | 0.9633 |
| `800/150` | 27 | 98.67% | 96.00% | 0.9627 |
| `1000/200` | 27 | 98.67% | 96.00% | 0.9627 |

## Citation Sanitization (Deterministic Mock LLM Emitting `[Source 1]` + Fabricated `[Source 99]`)
- **Validation (105-Q, `t=0.25`):** `94/94` answered questions kept ONLY valid citations (**100.0%**); `11` abstained.
- **Held-out (25-Q, `t=0.25`):** `22/22` (**100.0%**); `3` abstained.

## Unverified Live LLM Metrics
- **Faithfulness, Answer Correctness, Hallucination Rate against live Gemini:** **NOT RUN** (no approved `GOOGLE_API_KEY` or testing budget; `ragas`/`deepeval`/`promptfoo` unavailable offline).
