# Benchmark

Dataset: 35-case strict RAG Human Golden  
Version: `rag_golden_v1`  
Run: `results/2026-09-02_production_v4/`  
Run ID: `b42ea704bc5d9a256ec4`  
Git commit: `f0f67735caaace1b2efa7b210a60ee8d8995d236`  
Production: Modal QueryRewriter/embedding, current reranker, `deepseek-chat` answer generator  
Judge: `gemini-3.6-flash`, max output 8192

## Production generation and citation results

| Metric | TEST (7) | ALL Human Gold (35) |
|---|---:|---:|
| Generation completed | 7/7 | 35/35 |
| Retrieval Hit@1 | 1.0000 | 0.9714 |
| Retrieval Recall@5 | 1.0000 | 0.9714 |
| Retrieval MRR | 1.0000 | 0.9714 |
| Citation precision | 0.3333 | 0.3762 |
| Citation recall | 0.4286 | 0.4429 |
| Citation coverage | 0.2500 | 0.2392 |
| Citation failure rate | **1.0000** | **0.9429** |

The production answer/citation run is complete and reproducible. On all 35 cases it records 32
missing-citation failures, 24 wrong-citation failures, one retrieval miss, one follow-up context
failure and one reranker degradation.

## RAGAS status

RAGAS is `RESUMABLE_EXTERNAL_QUOTA_BLOCKER`: 0/35 v4 cases have completed judge metrics. Gemini
reported the daily free-tier limit of 20 requests for `gemini-3.6-flash`. The exact first failed
case is `gold_001`, metric `faithfulness`; there was no completed v4 case/metric before the blocker.
All later judge calls were paused while generation continued. Resume must keep run ID
`b42ea704bc5d9a256ec4`, Golden SHA256 and corpus checksum unchanged and will reuse the 35 stored
answers rather than regenerate them.

Earlier v1-v3 attempts are preserved as adapter/model-compatibility audit history and are not mixed
into v4 metrics. RAGAS token/cost is unavailable because the installed adapter does not expose
trustworthy usage; unsupported-claim rate remains unavailable rather than fabricated.
