# Golden Retrieval V2 — final benchmark report

**Headline: Stage-2 is worse than Stage-1. DeepSeek remains the best rewriter.
Do not ship Stage-2.**

Batch `workshop-2026-q3` · 61 frozen human-labelled cases · 2026-08-22

---

## 1. Human review validation

Validated before freezing. Labels were read as-is; nothing was auto-corrected and no
`seed_relevant_id` was ever copied into `gold_relevant_ids`.

| check | result |
|---|---|
| total candidates = 98 | **98** ✅ |
| OK = 61 | **61** ✅ |
| REJECT = 37 | **37** ✅ |
| every OK row has non-empty `reviewer_gold_relevant_ids` | ✅ |
| every REJECT row has empty `reviewer_gold_relevant_ids` | ✅ |
| all gold Fact IDs exist in the frozen GOLDEN corpus | ✅ (48 distinct of 78) |
| no TRAIN Fact ID appears as gold | ✅ 0 |
| no duplicate candidate IDs | ✅ 0 |

**Validation failures: 0.**

Gold ids per case: min 1, max 2, mean 1.07 — 4 cases where the reviewer expanded beyond
the seed Fact. Combined with 37 rejections, the sheet shows real review rather than a
rubber stamp.

## 2. Frozen Golden V2

```
cases frozen              61      (37 dropped, all reviewer_status=reject)
GOLDEN fact corpus        78 facts / 3 sources
distinct gold facts used  48
needs_rewrite true/false  46 / 15
seed_is_gold_rate         1.00

benchmark   query_rewriter_dataset/golden_retrieval/output_domain_v2/golden_retrieval.jsonl
manifest    query_rewriter_dataset/golden_retrieval/output_domain_v2/golden_retrieval_manifest.json
golden_file_sha256      bf63779f3812317cc7e65b082c835a8720acd3caf74a70cf52ac555a1d75bcef
fact_corpus_sha256      a9574c731a2885b58d1c6164284cffa3947e574ee9c048745ece3de82b6bc4fc
split_manifest_sha256   a9f4cce5574eda40b4f184f0709a46725ae473a02fe7829d2302d14240858161

GOLDEN source IDs
  178b2e81-53f0-496c-b3ea-ec189c09bd4b
  317c3675-8a87-42be-8b9c-513f9ad3530a
  bc9632d8-d0c8-4c03-9404-bfba43b45994
```

## 3. What was held constant

All four systems ran over the same 61 cases, same `conversation_history`, same
`original_query`, same production `retrieve_facts` (unmodified, CANDIDATE_K=30,
FINAL_K=8, over-fetch 60), same database snapshot, same per-case ACL user (the Fact's
real `audio_jobs.user_id`), same `gold_relevant_ids`, and one scoring implementation in
`bench_score.py`. The only variable is `rewritten_query`.

Ranking is scored over the GOLDEN projection, matching how the labels were produced —
the reviewer judged the GOLDEN list, so grading against the raw production list would
score documents nobody labelled. `first_relevant_rank_production` is recorded per case
so the projection can be audited.

DeepSeek used the production `REWRITE_PROMPT` copied verbatim from
`src/agents/nodes/query_rewriter.py`, including its fall-back-to-original behaviour.
Both Qwen adapters were verified by SHA256 on Kaggle before inference and decoded
greedily with identical settings on the same 4-bit base.

## 4. Results

| system | Hit@1 | Hit@3 | Hit@5 | Hit@10 | R@1 | R@3 | R@5 | R@10 | MRR |
|---|---|---|---|---|---|---|---|---|---|
| No-Rewrite | 0.7213 | 0.8525 | 0.9016 | 0.9672 | 0.6885 | 0.8361 | 0.8934 | 0.9590 | 0.8032 |
| **DeepSeek** | **0.9672** | **1.0000** | **1.0000** | 1.0000 | **0.9426** | **0.9918** | **1.0000** | **1.0000** | **0.9809** |
| Stage-1 Qwen | 0.9180 | 0.9672 | 0.9836 | 0.9836 | 0.8852 | 0.9590 | 0.9836 | 0.9836 | 0.9432 |
| Stage-2 Qwen | 0.8689 | 0.9344 | 0.9508 | 1.0000 | 0.8361 | 0.9262 | 0.9426 | 0.9918 | 0.9094 |

Latency (mean ms):

| system | rewrite | retrieval | total |
|---|---|---|---|
| No-Rewrite | 0 | 601 | 601 |
| DeepSeek | 1,039 | 322 | 1,360 |
| Stage-1 | 2,242 | 310 | 2,553 |
| Stage-2 | 1,890 | 317 | 2,207 |

Qwen latency is Kaggle T4 4-bit inference and is not comparable to a production serving
setup; DeepSeek's is a real API call.

## 5. Paired comparisons (first relevant rank)

| comparison | wins | ties | losses |
|---|---|---|---|
| Stage-2 vs Stage-1 | **2** | 53 | **6** |
| Stage-2 vs DeepSeek | **1** | 52 | **8** |
| DeepSeek vs No-Rewrite | **17** | 43 | **1** |

Rewriting clearly helps: DeepSeek beats No-Rewrite 17–1. But Stage-2 loses to both
Stage-1 (2–6) and DeepSeek (1–8). Stage-2 did not improve on Stage-1; it regressed.

## 6. Why Stage-2 regressed

Stage-2 under-rewrites. It learned to substitute the pronoun and stop, keeping the
conversational scaffolding, where a retrieval query needs proper nouns.

| system | queries changed | ctx-dep changed | mean words | mean words added | still starts "Vậy/Còn/Thế" |
|---|---|---|---|---|---|
| No-Rewrite | 0/61 | 0/46 | 11.9 | 0.0 | 33 |
| DeepSeek | 61/61 | 46/46 | 20.2 | +8.2 | 0 |
| Stage-1 | 49/61 | 46/46 | 17.6 | +5.7 | 0 |
| **Stage-2** | **34/61** | **34/46** | **14.0** | **+2.1** | **26** |

Stage-2 left 12 of 46 context-dependent queries untouched, and 26 of its outputs still
open with a discourse connector. Every one of the 6 losses to Stage-1 is the same shape:

```
gold_060  rank 5 -> 9
  ORIG  Còn cách tính phí thì sao?
  S1    Cách tính phí của khách hàng ngân hàng này như thế nào?
  S2    Còn cách tính phí thì sao?            <- unchanged

gold_076  rank 1 -> 4
  ORIG  Còn cái thứ hai thì sao?
  S1    Cách tiếp cận thứ hai trong tư duy làm sản phẩm là gì?
  S2    Vậy cách tiếp cận thứ hai thì sao?    <- pronoun resolved, scaffolding kept

gold_094  rank 2 -> 6
  ORIG  Cụ thể việc đó là làm gì?
  S1    Việc xử lý video của anh Duy là gì?
  S2    Cụ thể việc xử lý video bằng AI là làm gì?   <- lost "anh Duy"
```

**This traces directly to a decision recorded in the Stage-2 training report (§8, bug 3).**
When the SFT generator was accepting 0/9 cases, the prompt was rewritten as a strict
minimal-edit recipe: *copy `original_query` verbatim, replace only the pronoun with a
phrase copied verbatim from history, add at most 8 words, never copy a 3-gram from the
Fact.* That fixed the accept rate (0/9 → 20/20) and produced 364 clean cases — and it
taught the model a **minimal-edit objective**.

Minimal edit is the right target for grading rewrite *wording* against a gold rewrite.
It is the wrong target for *retrieval*, which rewards keyword-rich standalone queries —
exactly what the production prompt asks for ("Đủ danh từ riêng"). The SFT validator's
`max_added_content_tokens=10` and no-3-gram-from-Fact rules enforce brevity by design.

So Stage-2 was trained faithfully on the wrong objective. The training loss was
genuinely good (eval 0.1838) because it measures agreement with those minimal gold
rewrites. The benchmark measures something else, and that is the whole reason the
benchmark exists.

**Nothing was tuned after seeing these results.** This diagnosis is reported, not acted
on.

## 7. Read this before drawing conclusions

**The corpus is small and the task is nearly saturated.** 78 GOLDEN facts, 61 cases.
DeepSeek reaches Hit@3 = 1.0000; there is no headroom to demonstrate an improvement even
if one existed. Differences of one or two cases move Hit@1 by ~1.6 points.

**Every standalone case is solved by everyone.** All four systems score 15/15 Hit@1 on
the `needs_rewrite=false` cases. The entire signal lives in the 46 context-dependent
cases (No-Rewrite 29/46 · Stage-2 38/46 · Stage-1 41/46 · DeepSeek 44/46).

**No decision/commitment coverage.** The frozen corpus inherits the batch limitation:
1 usable `decision` and 0 `commitment` facts, so those query types are unmeasured.

**One owner, one programme, last-30-minutes segments.** Q&A and wrap-up are
over-represented relative to presentation content.

## 8. Recommendation

1. **Do not replace production DeepSeek.** It wins on every metric and is ~1.2 s faster
   end-to-end than either Qwen.
2. **Do not ship Stage-2.** It is worse than the Stage-1 adapter it was built from.
   Stage-1 remains the better local candidate if you want to move off the API.
3. If Stage-2 is retried, the fix is in the **data objective, not the hyperparameters**:
   generate gold rewrites that are keyword-rich standalone search queries (the
   production contract), and score them with a validator built for that target rather
   than the minimal-rewrite SFT validator. That is a new dataset, not a re-tune — and it
   must not be evaluated on this frozen benchmark more than once.
4. Growing the GOLDEN corpus past ~78 facts is what would make these numbers able to
   discriminate at all.

## 9. Artifacts

```
docs/GOLDEN_V2_BENCHMARK_REPORT.md                                  this file
query_rewriter_dataset/golden_retrieval/output_domain_v2/
  golden_retrieval.jsonl                61 frozen cases
  golden_retrieval_manifest.json        FROZEN manifest + hashes
  benchmark_predictions.jsonl           244 rows (4 systems x 61)
  benchmark_metrics.json                all metrics + paired comparisons
  rewrites_no_rewrite.jsonl  rewrites_deepseek.jsonl
  rewrites_stage1.jsonl      rewrites_stage2.jsonl
query_rewriter_dataset/golden_retrieval/bench_rewrite.py   rewrite producers
query_rewriter_dataset/golden_retrieval/bench_score.py     shared retriever + scorer
query_rewriter_finetune/bench_qwen_rewrites_kaggle.ipynb   Qwen inference (Kaggle)
```

Each prediction row carries `case_id`, `original_query`, `rewritten_query`,
`retrieved_fact_ids` (ranked), `gold_fact_ids`, `first_relevant_rank`, and the three
latencies.

Nothing was retrained. No prompt or hyperparameter was changed after Golden results were
seen. No Golden label was modified.
