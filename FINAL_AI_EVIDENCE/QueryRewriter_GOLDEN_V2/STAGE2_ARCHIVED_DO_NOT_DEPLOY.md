# Stage-2 V1 — ARCHIVED, NOT FOR DEPLOYMENT

**Rejected for deployment 2026-08-22.** Kept for analysis only.

```
sha256   b70d612c6504a8e3647c566f03723e74875f84ab98b87049667f198e6493873b
status   ARCHIVED / REJECTED
serving  the self-hosted QueryRewriter is stage1_adapter/adapter (sha256 7c9d4fb2…)
```

## Why

Golden Retrieval V2 (61 human-labelled cases, shared production retriever):

| | Hit@1 | Hit@3 | MRR |
|---|---|---|---|
| Stage-1 | **0.9180** | **0.9672** | **0.9432** |
| Stage-2 V1 | 0.8689 | 0.9344 | 0.9094 |

Head-to-head on first-relevant-rank: Stage-2 **2 wins, 53 ties, 6 losses** against the
Stage-1 adapter it was trained from.

Stage-2 under-rewrites. It resolves the pronoun and keeps the conversational
scaffolding, where retrieval needs proper nouns:

```
ORIG  Còn cách tính phí thì sao?
S1    Cách tính phí của khách hàng ngân hàng này như thế nào?   rank 5
S2    Còn cách tính phí thì sao?   (unchanged)                  rank 9
```

The cause is the training-data objective, not the hyperparameters: the SFT prompt was
rewritten as a strict minimal-edit recipe to rescue a 0/9 accept rate, and the model
learned minimal edit faithfully. Its eval loss (0.1838) was genuinely good — it measured
agreement with those minimal gold rewrites, which is not what retrieval rewards.

Full analysis: `docs/GOLDEN_V2_BENCHMARK_REPORT.md` §6.
Training provenance: `STAGE2_TRAINING_REPORT.md` in this directory.

## If Stage-2 is revisited

Not in progress. A retry needs a **redesigned data objective** — gold rewrites as
keyword-rich standalone search queries matching the production contract ("Đủ danh từ
riêng"), with a validator built for that target rather than the minimal-rewrite SFT
validator — and a **fresh unseen evaluation set**. Golden V2 has been used and can no
longer serve as an honest held-out benchmark for a model tuned in response to it.
