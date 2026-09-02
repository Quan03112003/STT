# Benchmark

Dataset: FactExtractor Golden V2 Closed World  
Version: `fact_extractor_golden_v2`  
Run: `results/2026-09-02_production_v2/`  
Git commit: `f0f67735caaace1b2efa7b210a60ee8d8995d236`  
Model/backend: production `deepseek-chat`, OpenAI-compatible provider

## Main results

| Metric | Score |
|---|---:|
| Meetings / Golden facts | 30 / 778 |
| Predicted / matched facts | 1,932 / 225 |
| Fact Precision | 0.1165 |
| Fact Recall | 0.2892 |
| Fact F1 | 0.1661 |
| Type macro-F1 | 0.0588 |
| Hallucination rate | **0.8835** |
| Missed-fact rate | **0.7108** |
| Owner accuracy (n=51) | 0.4314 |
| Due-date accuracy (n=4) | 0.0000 |
| Numeric-value accuracy (n=41) | 0.1951 |
| Evidence grounding accuracy (n=225) | 0.9600 |

Per-type F1: decision 0.0513, commitment 0.0821, risk 0.0179, open_question 0.0000,
info 0.1429. The run completed all 30 meetings through production and preserved predictions,
one-to-one matches and failures.

## Important failures

There are 1,707 hallucinated predictions and 553 missed Golden facts. The matcher threshold and
weights were fixed before inference. Status is `DEVELOPMENT_ONLY`, not `FINAL`, because the Golden
manifest still declares `strict_human_only_taxonomy=false`: 409 added facts retain the documented
AI-mapped five-way taxonomy caveat.
