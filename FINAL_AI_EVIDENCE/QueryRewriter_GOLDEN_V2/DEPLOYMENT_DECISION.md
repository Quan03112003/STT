# Deployment decision — P-034 QueryRewriter

**Decided 2026-08-22 by the project owner, after the Golden V2 benchmark.**

```
SELF-HOSTED QueryRewriter  =  LOCKED Stage-1 adapter
Stage-2 V1                 =  REJECTED for deployment, archived for analysis only
Stage-2 V2                 =  not in progress, may be revisited later
```

## What was decided

**Stage-1 is the current self-hosted QueryRewriter.**

```
adapter   stage1_adapter/adapter/
sha256    7c9d4fb23102ac11c9a9369aa01a37074a4c340a72f9177c820a19c9e697bde0
base      Qwen/Qwen2.5-7B-Instruct
lock      query_rewriter_finetune/configs/LOCKED.json  (FROZEN)
```

**Stage-2 V1 is rejected.** It is kept only so the regression can be studied.

```
adapter   stage2_adapter/
sha256    b70d612c6504a8e3647c566f03723e74875f84ab98b87049667f198e6493873b
status    ARCHIVED — NOT FOR DEPLOYMENT
```

## Evidence behind it

Golden Retrieval V2, 61 human-labelled cases, one shared production retriever
(`docs/GOLDEN_V2_BENCHMARK_REPORT.md`):

| system | Hit@1 | Hit@3 | MRR |
|---|---|---|---|
| No-Rewrite | 0.7213 | 0.8525 | 0.8032 |
| DeepSeek (production) | 0.9672 | 1.0000 | 0.9809 |
| **Stage-1** | **0.9180** | **0.9672** | **0.9432** |
| Stage-2 V1 | 0.8689 | 0.9344 | 0.9094 |

Stage-2 lost to Stage-1 head-to-head on first-relevant-rank: 2 wins, 53 ties, 6 losses.

Root cause: Stage-2 was trained on a **minimal-edit** objective (a prompt fix that rescued
a 0/9 accept rate), which is the wrong target for retrieval. It under-rewrites — 12 of 46
context-dependent queries left untouched, +2.1 mean words added versus +5.7 for Stage-1.
Full analysis in the benchmark report §6.

## Open engineering item before Stage-1 can actually serve

This decision selects the adapter. It does **not** by itself make Stage-1 servable,
because the production call site is not adapter-compatible yet:

```python
# src/agents/nodes/query_rewriter.py
llm = get_structured_llm(RewrittenQuery, temperature=0.0)   # function-calling
kq: RewrittenQuery = await ainvoke_ket_qua(llm, prompt, ten="QueryRewriter")
```

Production expects a **structured/function-calling** response shaped as
`RewrittenQuery{query: str}`. `get_structured_llm` is pinned to
`method="function_calling"` specifically because DeepSeek rejects
`response_format: json_schema`.

A Qwen LoRA adapter returns **plain text**, not a tool call. Both call sites
(`src/agents/nodes/rag_answer.py:60`, `src/services/chat_service.py:23`) go through
`rewrite_query`, so swapping in Stage-1 requires either:

* a serving layer that wraps the adapter's plain-text output back into
  `RewrittenQuery`, or
* changing `rewrite_query` to accept plain text when the self-hosted backend is active,
  keeping the DeepSeek path unchanged.

Whichever is chosen, `rewrite_query`'s existing "on error, return the original query"
fallback must be preserved — it is what stops a rewriter outage from breaking chat.

Also relevant to the choice: Stage-1 measured **2,553 ms** mean end-to-end versus
DeepSeek's **1,360 ms** on the benchmark. The Qwen figure is Kaggle T4 4-bit inference
and is not a production serving number, but self-hosting is not automatically faster.

## Scope of this decision

The benchmark ranked DeepSeek above Stage-1 (MRR 0.9809 vs 0.9432), and the benchmark
report recommended keeping production DeepSeek. This decision does not contradict that:
it names **which adapter is the self-hosted option**, not that the live DeepSeek path is
being switched off. Any actual cutover is a separate decision and needs the call-site
work above.

## Constraints carried forward

* Stage-1 adapter and `LOCKED.json` stay frozen — no further training, no config change.
* Golden Retrieval V2 is frozen. If Stage-2 V2 is ever attempted it needs a **fresh
  unseen evaluation set**; V2 has now been used and cannot serve as an honest held-out
  benchmark for a model tuned in response to it.
* Stage-2 V2 is **not** in progress.

## Known limits of the evidence

The benchmark is near-saturated — DeepSeek reaches Hit@3 = 1.0000 on a 78-fact corpus,
one case moves Hit@1 by ~1.6 points, and all four systems solve every standalone case
(15/15). The Stage-2 rejection is well supported (it loses on every metric and
head-to-head), but "Stage-1 vs DeepSeek" rests on a thin margin over few cases.
