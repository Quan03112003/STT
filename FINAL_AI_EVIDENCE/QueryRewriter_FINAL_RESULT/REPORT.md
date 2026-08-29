# QueryRewriter Final Evaluation

> **STATUS: the Golden benchmark is real and human-labelled, but it was already CONSUMED
> for model selection.** It is a validation benchmark, not an unseen final test set.

## Production Model

| | |
|---|---|
| Version | Stage-1 LoRA (stage1_general_viwiki) on Qwen2.5-7B-Instruct |
| Base | Qwen/Qwen2.5-7B-Instruct |
| Adapter | LoRA r=16 alpha=32, sha256 `7c9d4fb23102ac11…` |
| Note | Stage-2 exists but is ARCHIVED / REJECTED (stage2_adapter/ARCHIVED_DO_NOT_DEPLOY.md); it is not deployed. |

Fine-tuned, not a base LLM. Inputs: user message + up to 3 turns of history. Output: a single
rewritten query string.

## Modal Deployment

| | |
|---|---|
| App | `p034-query-rewriter` |
| App ID | `ap-wGBt6Dun7oCHCvEri06uAP` |
| Function/class | `QueryRewriter` |
| State | deployed |
| Deployed at | 2026-08-28 22:08:01+07:00 |
| Config | `QUERY_REWRITER_BACKEND=modal, QUERY_REWRITER_FALLBACK=deepseek` |

**Modal was NOT invoked during this evaluation.** benchmark_predictions.jsonl already holds the stage1 rewrites and their retrieval outcomes for all 61 cases; re-running would need DATABASE_URL against the live fact corpus and would only duplicate cached inference.

Production fallback is error-only: if the Modal backend raises, DeepSeek runs; if both fail,
retrieval uses the original query verbatim.

## Golden Benchmark

`Golden Retrieval V2` — **61 cases**, `evidence_tier=human_gold`,
manifest status `FROZEN`.
37 candidate cases were dropped by human reviewers.
48 unique gold facts;
46 cases need a rewrite, 15 are
already self-contained control cases.

Labels are `facts.id` UUIDs — retrieval relevance, not a human reference rewrite string. That
matches the production objective: QueryRewriter exists to improve retrieval, so it is scored
on retrieval, not on text similarity.

**Status: PREVIOUSLY_CONSUMED__MODEL_SELECTION_BENCHMARK**

This benchmark already decided a deployment: Stage-2 was rejected on 2026-08-22 citing these exact numbers (stage2_adapter/ARCHIVED_DO_NOT_DEPLOY.md). It is therefore a validation / model-selection benchmark, NOT an unseen final test set for the Stage-1 model that won that comparison.

## Leakage Check

Manifest forbids Stage-2 training from drawing on these source_ids or case_ids. Stage-1 was trained on stage1_general_viwiki (general ViWiki data), a different corpus from this product fact store, so the 61 cases are out-of-domain for Stage-1 training.

Manifest rule: *Stage-2 training must never draw from these source_ids or case_ids. gold_relevant_ids are human judgements, not seed_relevant_id.*

Caveat: Not verified row-by-row against the Stage-1 training CSVs; asserted from the training manifest's declared corpus.

## Evaluation Protocol

Retriever: `src.services.retrieval.retrieve_facts (unmodified)`, candidate_k=30,
final_k=8, retrieve_limit=60.
Scored over GOLDEN projection (matches how the labels were produced).

Both arms use the **same** retriever and the same fact corpus; only the query string differs.

## Original Query Baseline

| Metric | no_rewrite |
|---|---|
| Hit@1 | 0.7213 |
| Hit@3 | 0.8525 |
| Hit@5 | 0.9016 |
| Recall@1 | 0.6885 |
| Recall@3 | 0.8443 |
| MRR | 0.8032 |
| median first rank | 1.0 |
| total latency p50 | 311.6 ms |

## QueryRewriter Result

| Metric | Stage-1 (production) | DeepSeek (fallback) | Stage-2 (archived) |
|---|---|---|---|
| Hit@1 | **0.9180** | 0.9672 | 0.8689 |
| Hit@3 | **0.9672** | 1.0000 | 0.9344 |
| Hit@5 | **0.9836** | 1.0000 | 0.9508 |
| Recall@1 | **0.8852** | 0.9426 | 0.8361 |
| MRR | **0.9432** | 0.9809 | 0.9094 |
| rewrite latency p50 | 2164.4 ms | 1026.7 ms | 1846.4 ms |
| total latency p50 | 2466.8 ms | 1342.3 ms | 2150.2 ms |

## Retrieval Uplift

Production Stage-1 minus original-query baseline:

| Metric | Uplift |
|---|---|
| Hit@1 | **+0.1967** |
| Hit@3 | +0.1147 |
| Hit@5 | +0.0820 |
| Hit@10 | +0.0164 |
| Recall@1 | +0.1967 |
| MRR | +0.1400 |

Rewriting buys a large Hit@1 gain and costs ~2.2 s of added p50 latency. Note the DeepSeek
fallback scores **higher** than the deployed Stage-1 on every retrieval metric while being
~2× faster — the deployed model is not the best-measured system on this benchmark.

## Regression Analysis

Basis: rank of first relevant fact, production vs original query.

| Outcome | Cases |
|---|---|
| improved | **15** |
| unchanged | 44 |
| harmed | **2** |
| total | 61 |

Paired comparisons from the frozen run:

- stage2 vs stage1: stage2_wins=2, ties=53, stage2_losses=6, n=61
- stage2 vs deepseek: stage2_wins=1, ties=52, stage2_losses=8, n=61
- deepseek vs no_rewrite: deepseek_wins=17, ties=43, deepseek_losses=1, n=61

## Known Failure Cases

### Improved
- **gold_024** (`needs_rewrite=True`), first-relevant rank **3 → 1**
  - original: `Còn multi-agent thì sao?`
  - rewritten: `Về mặt tiết kiệm token, multi-agent như thế nào?`
- **gold_028** (`needs_rewrite=True`), first-relevant rank **4 → 1**
  - original: `Vậy nó chỉ tốn bao nhiêu tiền thôi?`
  - rewritten: `API chính chủ DeepSeek chỉ tốn bao nhiêu tiền khi chạy lâu ngày với lượng token lớn?`

### Unchanged (self-contained control — rewriter correctly left it alone)
- **gold_001** (`needs_rewrite=False`), first-relevant rank **1 → 1**
  - original: `Mô hình tổ chức startup hiện tại có phân chia vai trò rõ ràng giữa CEO, backend, frontend và design không?`
  - rewritten: `Mô hình tổ chức startup hiện tại có phân chia vai trò rõ ràng giữa CEO, backend, frontend và design không?`

### Harmed
- **gold_019** (`needs_rewrite=True`), first-relevant rank **9 → None**
  - original: `Cái đó cụ thể là gì vậy?`
  - rewritten: `Cụ thể, cái mà chúng ta cần cân nhắc trong trường hợp này là gì?`
- **gold_048** (`needs_rewrite=True`), first-relevant rank **1 → 3**
  - original: `Còn việc định nghĩa root check thì sao?`
  - rewritten: `Việc định nghĩa root check trong quá trình xử lý file dữ liệu khách hàng như thế nào?`

`gold_019` is the worst case: the gold fact fell out of the retrieved list entirely
(rank 9 → not found). The rewrite replaced a vague referent with generic filler
("cái mà chúng ta cần cân nhắc trong trường hợp này") instead of resolving it from history —
an intent-preservation failure, not a retrieval-ranking accident.

## Limitations

1. **Benchmark already consumed** for the Stage-1-vs-Stage-2 deployment decision. Numbers for
   the winner of a selection run are optimistically biased.
2. 61 cases from only 3 `source_id`s — narrow domain coverage.
3. Metrics are cached from the 2026-08-22 frozen run, not re-executed today; re-running needs
   `DATABASE_URL` against the live fact corpus.
4. `job_id`-scoped cases are structurally insensitive to rewriting (see
   `eval/datasets/README_GOLDEN_RETRIEVAL.md`); delta there is always 0 by construction.
5. Retrieval uplift is not end-to-end answer quality.
6. Stage-1 is beaten by the DeepSeek fallback on this benchmark; deployment choice is not
   justified by these numbers alone.

## Reproduction Commands

```bash
.venv/bin/python scripts/build_final_ai_evidence.py
```

Full re-execution against the live DB (not run here):

```bash
python -m scripts.run_retrieval_eval --gold data/evaluation/golden_retrieval.json --output eval/results/retrieval_eval
```

## Artifact SHA256

| Artifact | SHA256 |
|---|---|
| `queryrewriter_benchmark_v1.jsonl` | `bf63779f3812317cc7e65b082c835a8720acd3caf74a70cf52ac555a1d75bcef` |
| golden file (manifest-declared) | `bf63779f3812317cc7e65b082c835a8720acd3caf74a70cf52ac555a1d75bcef` |
| fact corpus | `a9574c731a2885b58d1c6164284cffa3947e574ee9c048745ece3de82b6bc4fc` |
| split manifest | `a9f4cce5574eda40b4f184f0709a46725ae473a02fe7829d2302d14240858161` |
| `queryrewriter_result.json` | `15a7d5db3d9a513f25972f047995e15c8cf029a0f9a55f1f0eda46909804105a` |
| `frozen_threshold.json` | `e0efd0192f693184ec64f276e72edb79af4b9fb3dfc929d250f68c68f80bef1f` |
| `predictions.jsonl` | `f452c6dbdc14d317d6dd6c9f3389af6cf3c2bd8cdfb1ab69f70c0615a09ca5b4` |
| source `benchmark_predictions.jsonl` | `4c83a8571f21465019e35e58bdbe9028f262cfb314cff265b51f14dbe9b5a425` |
| source `benchmark_metrics.json` | `5198c2f4e6dcddc69d4dbff821e602b3b270d200418f757170181cb2f0ad7ee5` |
| Stage-1 adapter | `7c9d4fb23102ac11c9a9369aa01a37074a4c340a72f9177c820a19c9e697bde0` |
