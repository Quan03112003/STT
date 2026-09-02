# Methodology

```text
Question + history + ACL scope → optional production rewrite → production retrieval
→ optional reranker → production answer → stable citation resolution → deterministic metrics
→ optional RAGAS judge only when Human Golden requirements pass
```

Variants are `no_rewrite`, `production_rewriter`, `hybrid_rrf_no_reranker` and
`hybrid_rrf_current_reranker`. `[F#]` is resolved through prompt position to stable `facts.id`.
Checkpointing, retries, corpus/dataset/Git hashes and judge metadata are mandatory. Unsupported
claims are scored only with support labels or valid judge output.

RAGAS checkpoints are metric-granular. A 429/rate-limit/resource-exhausted/billing-quota error is
`RESUMABLE_EXTERNAL_QUOTA_BLOCKER`, not a benchmark failure. The first blocked event records the
last completed case/variant, failed case/variant and failed metric. Later judge calls pause while
non-judge work continues. Resume reuses the durable generated answer, skips successful metrics and
keeps the same run ID unless Golden, corpus, git commit, judge model or metric configuration changes.
API keys are loaded through dotenv into process memory and are never persisted.
