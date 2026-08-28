# Risk Assessor V2 — labeling report

Labeling only. **No model was fine-tuned.**

## 1. The V1 defect, measured

V1's `need_curator` was a relabelled copy of `asr_risk`:

| V1 | need_curator NO | need_curator YES |
|---|---|---|
| asr_risk LOW | **268** | 18 |
| asr_risk HIGH | 2 | **286** |

A model trained on that learns to predict ASR quality and copy it into the routing
decision — it never learns the routing question. The cause was **metric blindness**:
routing was decided from a single normalised WER gain, and `router_eval_core.norm_text`
casefolds and strips punctuation. Measured over all 720 Workshop segments that have a
DeepSeek output:

- `deepseek_gain_wer` is **exactly 0.0 on 527 of 720 (73.2%)**
- of those, only **62** gained nothing on any measure
- **476 were punctuation-only work** scored as worthless
- median `punctuation_gain` is **0.363**; DeepSeek's real contribution on Workshop is
  overwhelmingly sentence structure, almost never content

## 2. Two independent targets

| target | question | evidence used |
|---|---|---|
| `needs_correction` | Does RAW need fixing at all? | RAW vs GOLD **only** — the DeepSeek output is never consulted |
| `need_curator` | Is calling THIS Curator better than keeping RAW? | RAW vs GOLD **against** DEEPSEEK vs GOLD, content **and** structure |

They are genuinely independent — 340 segments need correction that this Curator fails to deliver:

| | curator NO | curator YES |
|---|---|---|
| **needs_correction NO** | 134 | 74 |
| **needs_correction YES** | **340** | 183 |

## 3. Shortcut check — the defect is gone

| asr_risk | curator NO | curator YES |
|---|---|---|
| LOW | 164 (57% of asr LOW) | 122 (43% of asr LOW) |
| MEDIUM | 89 (57% of asr MEDIUM) | 68 (43% of asr MEDIUM) |
| HIGH | 221 (77% of asr HIGH) | 67 (23% of asr HIGH) |

V1 read 94% one way for LOW and 99% the other for HIGH. V2's worst split is 77/23, and
`asr_risk LOW` now yields **122 routing-YES** — segments where ASR looks fine but the
Curator still adds real value. **418 of 731** routing labels changed from V1.

## 4. Metrics (section C) — every field, both normalised and not

`scripts/risk_metrics.py` computes per record: `raw_to_gold_wer/cer/similarity`,
`deepseek_to_gold_wer/cer/similarity`, `deepseek_gain_wer/cer/similarity`,
`punctuation_gain`, `raw/deepseek_to_gold_punct_similarity`, `deepseek_content_preserved`,
`deepseek_identical_to_raw`. Similarity and punctuation figures are computed on the raw
strings so punctuation and capitalisation are visible; WER/CER stay comparable with every
frozen Curator benchmark in this repo.

`punct_profile` erases content words and keeps only punctuation marks and a marker per
capitalised word, so comparing two profiles measures **only** structural work.

## 5. Thresholds — read off the distribution, not invented

`scripts/audit_risk_metric_distribution.py` prints the evidence for each:

| constant | value | why this number |
|---|---|---|
| `NC_NO_MAX` | 0.0 | 189/731 segments have normalised WER exactly 0 — same words, nothing to correct |
| `NC_YES_MIN` | 0.10 | p75 of `raw_to_gold_wer` is 0.1514; above 0.10 more than a tenth of words differ, past any filler-word disagreement |
| `CUR_BETTER_WER` | 0.03 | p90 of `deepseek_gain_wer` is 0.0213, so 0.03 is outlier-grade content repair (46 segments) |
| `CUR_WORSE_WER` | −0.02 | only 9 segments fall below it — real damage, not noise |
| `CUR_PUNCT_STRONG` | 0.55 | p75 of `punctuation_gain` is 0.558: top-quartile structural work (160 segments) |
| `CUR_PUNCT_NONE` | 0.05 | at or below this the structure change is indistinguishable from noise |
| `CUR_PRESERVE_MIN` | 0.90 | below this DeepSeek dropped RAW content rather than rewriting it |

## 6. DeepSeek as secondary judge only (section D)

| target | decided by metrics | sent to DeepSeek |
|---|---|---|
| `needs_correction` | **470** (64%) | 261 |
| `need_curator` | **275** (38%) | 456 |

**560 of 731 segments** were arbitrated — the union of the two grey bands, not a
blanket relabel. Every call is cached by `sha256('v2|' + prompt)`; re-running costs nothing.
The prompt hands the model the metrics and states plainly that WER cannot see punctuation,
so it arbitrates informed rather than guessing from the text alone.

Where a metric was decisive and the LLM disagreed, the **metric wins** — it looked at
exactly the two texts the label is defined over — and the record goes to review:
`llm_said_need_curator_NO_metrics_said_YES` 47, `..._needs_correction_YES_metrics_said_NO` 9,
`..._NO_metrics_said_YES` 4.

## 7. Synthetic Number/Date corpus

**8000 samples**, 16 categories, 4 registers, seed `20260828`.

| category | n | | category | n |
|---|---|---|---|---|
| date | 547 | | decimal | 541 |
| duration | 656 | | full_date | 483 |
| government | 526 | | integer | 543 |
| large_number | 404 | | measurement | 704 |
| model_name | 404 | | money | 509 |
| ordinal | 337 | | percentage | 593 |
| time | 499 | | version | 488 |
| year | 452 | | year_range | 314 |

**This fixes the class that could not be trained.** `number_risk` in the accepted pool:

| | LOW | MEDIUM | HIGH |
|---|---|---|---|
| V1 Workshop | 463 | 7 | **1** |
| V2 merged | 3019 | 238 | **5208** |

Quality rules that shaped the generator, each fixing a real defect found by inspection:

1. **Type-constrained slots.** The first version paired any number with any template and
   produced fluent nonsense — *"Thời gian xử lý hiện tại là năm 2027"*, *"Dung lượng file
   ghi âm khoảng ngày 11/9"*. Templates now declare which number KINDS they accept, and
   `duration`/`size` are split by unit so a cache hit is never measured in months and a
   server never has 97 kilometres of RAM.
2. **32% negatives.** RAW already carries correct digits, so the model learns that a
   sentence containing a number is not automatically HIGH risk. Without them the head
   degenerates into a number detector.
3. **RAW imitates PhoWhisper**, not clean text: usually unpunctuated, sporadic sentence-
   initial capitals, fillers, honest repetition — repetition never inside a number span,
   which would corrupt the value the sample is labelled against.
4. **Round-tripped through the production parser** `src/services/vi_numerals.numeralize`:
   7886 agree, 449 refused (the parser's documented
   refusal on ambiguous words like "năm"), **68 conflicts dropped**. Reconciliation
   accepts the parser's conservative splits ("100","57" -> 157) using the same rule the
   production Curator guard uses.

`need_curator` is **null** on every synthetic record. There is no DeepSeek output for a
sentence nobody spoke, and inventing a routing label would fabricate the exact measurement
this dataset exists to make honestly. Each record carries `trainable_targets` so this is
explicit rather than a null the consumer has to interpret.

## 8. Merged dataset

**8731 records** = 731 Workshop + 8000 synthetic. 
ACCEPTED 8465, REVIEW 266.

| label | accepted distribution |
|---|---|
| `abnormal_risk` | HIGH 23, LOW 8349, MEDIUM 93 |
| `asr_risk` | HIGH 112, LOW 8249, MEDIUM 104 |
| `need_curator` | NO 310, YES 155 |
| `needs_correction` | NO 2751, YES 5714 |
| `number_risk` | HIGH 5208, LOW 3019, MEDIUM 238 |
| `technical_risk` | HIGH 143, LOW 7364, MEDIUM 958 |

## 9. Split safety

- No random split performed. Every record carries `group_key`: `audio_job_id` for
  Workshop (split by whole job, never inside one), number category for synthetic.
- 26 group keys total.
- **The frozen Government Benchmark V1 is not included and was not labeled.**

## 10. Files

| file | rows |
|---|---|
| `risk_assessor_v2.jsonl` | 8731 merged |
| `risk_assessor_v2_accepted.jsonl` | 8465 |
| `risk_labels.jsonl` / `review_queue.jsonl` | Workshop only, 465 / 266 |
| `summary_workshop.json`, `manifest.json` | counts, policy, SHA256 |
| `cache/deepseek_arbitration.jsonl` | 560 cached arbitrations |
| `../risk_number_synthetic_v1/number_samples.jsonl` | 8000 |

Builders: `risk_metrics.py`, `audit_risk_metric_distribution.py`,
`build_risk_assessor_v2.py`, `vi_number_speech.py`,
`build_risk_number_synthetic_v1.py`, `merge_risk_assessor_v2.py`

## 11. Not done

No Qwen was trained. No Gold was modified. No git add/commit/push.
