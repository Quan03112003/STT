# Curator Router Benchmark V1 — Government-domain verdict (Phase 1)

**Verdict: `GOV_DEEPSEEK_WINS`.** Modal deployment of checkpoint-22 is **not** justified by this benchmark.

> **Scope limit.** Workshop/IT and FLEURS have no usable production-confidence coverage, so this is a
> **Government-domain architecture verdict**, not a universal Curator verdict. Nothing here says
> DeepSeek or Qwen wins globally.

> **Confidence-metric limit.** Production confidence is `min(word probability)` over a **diarization
> turn**. The value calibrated here is `min(word probability)` over a **gold segment/window**,
> recomputed from the stored word probabilities of the same PhoWhisper run. The formula is preserved,
> the segmentation is not. **T is a Government reconstructed-confidence threshold and must not yet be
> claimed to transfer to production.** The Workshop diagnostic below shows it does not transfer as-is.

## Final Government benchmark — 77 segments, 16 blocks, gov_003 / gov_013 / gov_021

| | RAW | DeepSeek | Qwen-all | Routed-Qwen |
|---|---|---|---|---|
| **WER** | 0.0888 | **0.0708** | 0.0867 | 0.0871 |
| **CER** | 0.0658 | **0.0537** | 0.0645 | 0.0647 |
| exact match | 0.2727 | **0.3506** | 0.2338 | 0.2727 |
| structure (count/id/order) | 1.00 | 1.00 | 1.00 | 1.00 |
| **severe** | **0** | **0** | 4 | 2 |
| unsupported entity | 0 | 0 | 4 | 2 |
| unsupported number/code | 0 | 0 | 1 | 1 |
| improved vs RAW | — | **30** | 13 | 4 |
| regressed vs RAW | — | **4** | 11 | 3 |
| unchanged vs RAW | 77 | 43 | 53 | 70 |
| guard rejects | 0 | **0** | 9 | 6 |
| batch structure failures | 0 | 0 | 2 | 2 |
| route % | 0% | 100% | 100% | 24.68% |
| latency / block | — | 4.8 s (API) | 45.4 s (T4) | 45.4 s (T4) |

Hard gate `severe == 0`: **RAW and DeepSeek pass. Qwen-all (4) and Routed-Qwen (2) fail.**

## MODEL-ONLY vs MODEL+GUARD — who actually produced the number

| system | WER model-only | WER +guard | severe model-only | severe +guard | unsup. entity model-only | +guard |
|---|---|---|---|---|---|---|
| DeepSeek | **0.0645** | 0.0708 | 0 | 0 | 0 | 0 |
| Qwen-all | 0.2101 | 0.0867 | 7 | 4 | 16 | 4 |
| Routed-Qwen | 0.1677 | 0.0871 | 3 | 2 | 11 | 2 |

Read this row by row. **checkpoint-22's own output is 2.4× worse than doing nothing** (0.2101 vs RAW
0.0888); the guard is what drags it back to parity. Qwen-all's respectable-looking 0.0867 is almost
entirely the guard reverting damage, not the model correcting text. DeepSeek is the opposite: its
unguarded output is the best number in this whole study, and the guard costs it 0.006.

## Per source (same frozen T throughout — no per-event tuning)

| source | segs | RAW | DeepSeek | Qwen-all | Routed-Qwen | route % |
|---|---|---|---|---|---|---|
| gov_003 (QH opening, read) | 54 | 0.0858 | **0.0612** | 0.0883 | 0.0864 | 3.7% |
| gov_013 (PM Q&A, spontaneous) | 2 | 0.0915 | **0.0757** | 0.0915 | 0.0915 | 100% |
| gov_021 (minister Q&A) | 21 | 0.0898 | **0.0747** | 0.0856 | 0.0870 | 71.4% |

DeepSeek wins every source. Routed-Qwen never beats RAW by a meaningful margin on any of them.

## Threshold calibration (Government DEV, 88 segments, benchmark untouched)

| T | routed | routed % | accept | reject | WER | CER | severe | unsup. entity |
|---|---|---|---|---|---|---|---|---|
| ROUTE_NONE | 0 | 0.0% | 0 | 0 | 0.0620 | 0.0525 | 0 | 0 |
| 0.2626 | 6 | 6.8% | 6 | 0 | 0.0616 | 0.0526 | 0 | 0 |
| **0.3388** | **9** | **10.2%** | **8** | **1** | **0.0613** | 0.0523 | **0** | **0** |
| 0.4381 | 12 | 13.6% | 11 | 1 | 0.0607 | 0.0522 | **1** | 2 |
| 0.5045 | 15 | 17.1% | 14 | 1 | 0.0600 | 0.0518 | 1 | 2 |
| 0.6306 | 18 | 20.4% | 17 | 1 | 0.0597 | 0.0516 | 1 | 2 |
| 0.7582 | 22 | 25.0% | 21 | 1 | 0.0610 | 0.0527 | 1 | 2 |
| 0.8066 | 28 | 31.8% | 27 | 1 | 0.0613 | 0.0528 | 1 | 2 |
| 0.8977 | 34 | 38.6% | 33 | 1 | 0.0616 | 0.0533 | 1 | 2 |
| 0.9577 | 41 | 46.6% | 40 | 1 | 0.0613 | 0.0535 | 1 | 2 |
| 0.9869 | 47 | 53.4% | 46 | 1 | 0.0616 | 0.0537 | 1 | 2 |
| 0.9960 | 54 | 61.4% | 53 | 1 | 0.0620 | 0.0541 | 1 | 2 |
| 0.9989 | 65 | 73.9% | 64 | 1 | 0.0620 | 0.0541 | 1 | 2 |
| ROUTE_ALL | 88 | 100.0% | 87 | 1 | 0.0620 | 0.0541 | 1 | 2 |

Safety cliff at **T ≥ 0.4381**: `gov_002_B10/S73` gains `unsupported_entity_insertion`
("Kính thưa Quốc hội" — never spoken). The Government LR-probe audit flagged the same segment, so
the detector is behaving consistently across experiments.

**T = 0.3388 frozen**, but the gain is **2 word edits out of 3082** (191 → 189). Block bootstrap
(10 000 resamples): ΔWER −0.00069, 95% CI **[−0.00246, +0.00063]**, P(routed better) = 0.723. The
interval spans zero. Read literally, the tie-break rule ("if effectively tied, take the lower routing
rate") selects ROUTE_NONE. T was frozen anyway so the benchmark could still measure the architecture —
and on the benchmark it did not clear a real margin either.

## Is confidence a useful routing signal?

**For finding bad RAW: yes.** Monotone across all five DEV quintiles, Spearman ρ = **−0.446**, p = 1.3e−5.

| DEV bucket | n | mean conf | RAW WER | RAW exact |
|---|---|---|---|---|
| [0.0000, 0.6284] | 18 | 0.328 | 0.0848 | 22.2% |
| [0.6284, 0.8979] | 17 | 0.789 | 0.0604 | 29.4% |
| [0.8979, 0.9938] | 18 | 0.964 | 0.0474 | 44.4% |
| [0.9938, 0.9993] | 16 | 0.998 | 0.0381 | 81.2% |
| [0.9993, 1.0000] | 19 | 1.000 | 0.0233 | 89.5% |

**For finding where Qwen helps: not established.**

| DEV bucket | n | RAW WER | Qwen WER | win | reg | tie | win rate | guard reject |
|---|---|---|---|---|---|---|---|---|
| [0.0000, 0.6284] | 18 | 0.0848 | **0.0752** | 8 | 2 | 8 | **44.4%** | 5.6% |
| [0.6284, 0.8979] | 17 | 0.0604 | 0.0783 | 1 | 4 | 12 | 5.9% | 0.0% |
| [0.8979, 0.9938] | 18 | 0.0474 | 0.0567 | 1 | 2 | 15 | 5.6% | 0.0% |
| [0.9938, 0.9993] | 16 | 0.0381 | 0.0085 | 1 | 0 | 15 | 6.2% | 0.0% |
| [0.9993, 1.0000] | 19 | 0.0233 | 0.0233 | 0 | 0 | 19 | 0.0% | 0.0% |

The bottom quintile is the only one where Qwen beats RAW and the only one with a high win rate — the
router premise is directionally right. But **Spearman(confidence, Qwen benefit) = −0.160, p = 0.136**,
and mean confidence of wins (0.516) vs regressions (0.708) differs at only p = 0.24 (Mann-Whitney).
**At n = 88 this is not a statistically established relationship.** One threshold on one scalar is not
enough; a richer risk router (numeral density, technical-term density, segment length, per-word
minimum position) is the honest next step, not a better-tuned T.

The clearest evidence against a single threshold: **12 of 77 benchmark segments had high confidence
and materially wrong RAW** (WER > 0.15) — the router leaves every one of them untouched, and they are
exactly where DeepSeek earns its win. Conversely **0 low-confidence segments had already-correct RAW**,
so routing wastes no GPU — it simply looks in the wrong place.

## What the metric cannot see

On DEV, 76/88 Qwen outputs differ from RAW, but only 20 differ after the evaluator's normalisation
(`norm_text` casefolds and strips punctuation). Punctuation and capitalisation — the Curator's most
visible work — are **invisible** to the WER/CER used by every Curator experiment to date.

Diagnostic only, not used for any selection: unnormalised DEV WER is RAW **0.2738** vs Qwen **0.1573**,
a 43% relative improvement the official metric scores as zero. This does not change the verdict
(DeepSeek does that job at least as well and without hallucinating) but it means "WER unchanged" must
never be read as "the Curator did nothing".

## Workshop transfer check — DIAGNOSTIC ONLY

82 segments from a single `audio_job_id`, carrying the **real** production `Segment.confidence`.
Not used to tune T; T was already frozen.

| | value |
|---|---|
| confidence min / median / mean | 0.000 / 0.345 / 0.424 |
| routed at frozen T = 0.3388 | **48.78%** (40/82) |
| guard accepted / rejected | 28 / 12 |
| RAW WER → Routed-Qwen WER | 0.0586 → 0.0578 |
| severe (RAW → routed) | 0 → 0 |
| Qwen win / regression / tie | 7 / **22** / 43 |

**T does not transfer.** The same threshold routes 10% of Government DEV, 25% of the Government
benchmark, and 49% of Workshop, because the real turn-level distribution sits an order of magnitude
lower (median 0.34 vs 0.98). And where it does route, checkpoint-22 regresses 3× more often than it
wins. Any future production threshold must be calibrated on real diarized-turn confidence.

## Representative cases

**Qwen beats both (4 cases).** `gov_003_B2/S14`, conf 0.523 — Qwen 0.145 vs DeepSeek 0.145 vs RAW
0.161. Marginal, and it was not routed at T.

**DeepSeek beats both (25 cases).** `gov_003_B1/S4`, conf 0.997 —
RAW "…thời gian hai phẩy năm ngày… mùng sáu tháng mười một" → DeepSeek "…2,5 ngày… mùng 6/11"
(**WER 0.231 → 0.051**). Qwen produced "hai ngày", losing the 0.5. **High confidence, badly wrong RAW,
never routed** — this single case is the router's central failure.

**Both fail (1 case).** `gov_003_B1/S7`, conf 0.101, routed — RAW "khóa mười năm" (i.e. khóa XV);
Qwen emitted "khóa X, năm", inventing a Roman numeral and splitting the phrase; DeepSeek left it
alone. RAW 0.021 → Qwen 0.073.

**Guard correctly rejects (4 cases).** `gov_003_B5/S37` — Qwen inserted a 9-word run
(`large_insertion_run 9 words`) → reverted to RAW. `gov_021_B1/S1` — batch structure invalid, whole
batch reverted.

**High confidence, wrong RAW (12 cases).** The router's blind spot, described above.

**Low confidence, RAW already correct: 0 cases.** Routing is not wasteful; it is just aimed wrong.

## Answers

- **A. T selected:** 0.3388 (Government reconstructed confidence).
- **B. Routed at T:** 10.2% of DEV, **24.7%** of the benchmark, 48.8% of Workshop.
- **C. Does routed-Qwen beat RAW safely?** **No.** WER 0.0871 vs 0.0888 is within noise, and it fails
  the severe gate (2 > 0).
- **D. Does routed-Qwen beat DeepSeek?** **No** — worse on WER, CER, exact match, improved-vs-RAW, and
  it is the only one of the two that hallucinates.
- **E. Domains:** DeepSeek wins all three Government sources. No domain favours Qwen.
- **F. Remaining failure modes:** invented entities and Roman numerals, whole-clause insertion, batch
  structure loss (2 blocks), and a router blind to 12 high-confidence wrong segments.
- **G. Production architecture:** **keep DeepSeek**, keep the router disabled
  (`CURATOR_ROUTER_ENABLED=false`, the default), and keep the strengthened guard — it is what makes
  any Qwen path survivable and it costs DeepSeek only 0.006 WER while blocking real invention.

## Should checkpoint-22 be deployed to Modal next?

**No.** It loses to the incumbent on every quality metric, it is the only system that hallucinates, and
its unguarded output is 2.4× worse than doing nothing. Deploying an L4 GPU to serve it would add cost
and latency (45.4 s/block on a T4 vs 4.8 s) to make the transcript worse.
