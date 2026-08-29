# TemplateParser Final Evaluation

> **STATUS: NO VALID FINAL GOLDEN BENCHMARK EXISTS FOR THE DEPLOYED MODEL.**
> Binary placeholder detection was measured and is reported below. `field_key` and
> `person_role` are **not scoreable** against the available gold. See *Golden Benchmark*.

## Model

| | |
|---|---|
| Version | TemplateParser Qwen V5 / checkpoint-77 |
| Base | Qwen/Qwen3-4B-Instruct-2507 |
| Adapter | LoRA, sha256 `d18ebf311f6b7f25…` |
| Production status | **CANARY** |
| Deployment | Modal `p034-templateparser-v5` (`ap-89PGfwkmGzJd0y43kqEfne`), class `TemplateParserV5`, GPU T4 |
| Deployed at | 2026-08-28 22:07:55+07:00 |
| Decoding | greedy (do_sample=False), max_new_tokens=256 |
| Backend config | `TEMPLATE_PARSER_BACKEND=qwen_v5, TEMPLATE_PARSER_FALLBACK_DEEPSEEK=false` |

Live health at evaluation time: `{"ok": true, "app": "p034-templateparser-v5", "base_model": "Qwen/Qwen3-4B-Instruct-2507", "adapter": "checkpoint-77", "micro_batch_size": 8}`

Architecture is **generative JSON classification**, not heuristic and not MiniLM. Production
`TemplateFieldParser.phan_tich` has three branches; Qwen V5 serves only the third:

1. DOCX has real Jinja `{{...}}` variables → `_doan_nhan_va_kieu`, a generic structured LLM.
2. `MinutesSectionScanner` matches → deterministic Vietnamese keyword mapping, no model.
3. otherwise `PlaceholderScanner` → `_classify_hits` → **Qwen V5 on Modal** (this evaluation).

## Golden Benchmark

`TemplateParser_Golden_V5_FINAL.csv` — 34 rows, GOLDEN split,
sha256 `55ab1c198a51adcb…`, declared in `QWEN_V5_DATA_LOCK.json`.

**Status: NOT_A_VALID_FINAL_BENCHMARK_FOR_THIS_MODEL**

Two independent problems. (1) LABEL-SPACE MISMATCH: the GOLDEN field_key vocabulary is Vietnamese snake_case (ngay_hop, dia_diem, trich_yeu) while the deployed checkpoint-77 emits English keys (meeting_date, location, case_number); person_role likewise (MEETING_CHAIR vs PRESIDENT). The two label spaces are disjoint, so field_key and role cannot be scored against this gold. (2) The dataset lock that produced this GOLDEN split is 'NOT_FROZEN__DATA_GATE_FAILED' with ready_for_v5_training=false, i.e. it was never approved as the promotion set for the model now deployed.

Vocabulary evidence:

- gold `field_key`: `chu_tri`, `chuc_vu`, `dia_diem`, `don_vi`, `muc_dich_chuong_trinh`, `ngay_hop`
- predicted `field_key`: `case_number`, `company_name`, `date`, `document_number`, `incident_location`, `location`

Composition is also weak on its own terms: 33 positive vs
1 negative row, and 22 of 34 rows are
`SOURCE_DERIVED_RECONSTRUCTION` rather than real documents. The lock file itself records
blocking gates including *"negative supervision effectively absent"* and
*"GOLDEN is 22/34 SOURCE_DERIVED_RECONSTRUCTION"*.

### TRAIN / DEV / FINAL BENCHMARK

| Split | Rows | Used for |
|---|---|---|
| TRAIN | 367 | model training (of the *prep* corpus, not verified as ckpt-77's corpus) |
| DEV | 96 | checkpoint selection (`MODEL_MANIFEST.json`: "Selected by DEV") |
| GOLDEN | 34 | this evaluation |

## Leakage Check

Four axes, GOLDEN against both TRAIN and DEV — **0 overlap on every axis**:
`fingerprint`, `model_input`, `original_filename`, `family`.

Leakage against the data that actually trained checkpoint-77 could NOT be verified: that training corpus is not identified by MODEL_MANIFEST.json and the label spaces differ, so this check covers only the TRAIN/DEV splits sitting beside this GOLDEN file.

## Evaluation Protocol

Inference only against the already-deployed Modal app. No deploy, no rebuild, no retraining.
Rows are fed as the four production scanner fields (`raw`, `context_before`, `previous_line`,
`context_after`) through the unmodified production client `predict_candidates` — never the
pre-rendered `model_input` string.

One candidate per RPC: one candidate per RPC; the deployed service validates a whole batch and raises on the first schema-invalid generation, which would discard every valid row in that batch.

## Final Metrics

Binary placeholder detection (34 rows):

| Metric | Value |
|---|---|
| Precision | 0.9667 |
| Recall | 0.8788 |
| F1 | 0.9206 |
| Accuracy | 0.8529 |
| TP / FP / FN / TN | 29 / 1 / 4 / 0 |

**Precision here is close to meaningless**: the set holds exactly one negative row, and the
model misclassified it (TN = 0). Specificity is 0/1. Nothing about false-positive behaviour
can be concluded, which is precisely the failure mode the data lock flagged as unmeasurable.

## Per-Class Metrics

**Not reported.** Per-class field_key metrics are undefined across disjoint label spaces; reporting them would imply a comparison that does not exist.

## Error Analysis

34 of 34 rows are wrong under a strict end-to-end reading
(accepted **and** exact `field_key`), but 29 of those are the
vocabulary mismatch rather than model error. Genuine detection errors:

- missed placeholders (gold positive, model rejected): **4**
- false placeholders (gold negative, model accepted): **1**
- schema violations / call failures: **1**

### Production defect observed

checkpoint-77 generated field_type='date_time', which is outside the server's Literal['text','date','currency','number']. src/modal/templateparser_v5.py raises ValueError for the WHOLE batch, and with TEMPLATE_PARSER_FALLBACK_DEEPSEEK=false the exception propagates, so one bad candidate can fail an entire template parse.

Row `6552867552bbd8b6…` triggered it.

## Known Limitations

1. No valid final benchmark for `field_key` / role — the headline capability is unmeasured.
2. 34 rows, 1 negative: no false-positive characterisation is possible.
3. 22/34 rows are reconstructions, not real user documents.
4. The corpus that actually trained checkpoint-77 is not identified anywhere in the repo, so
   leakage against it could not be checked.
5. Model is `CANARY`; these numbers do not establish production readiness.

## Reproduction Commands

```bash
.venv/bin/python scripts/eval_templateparser_v5_golden.py
.venv/bin/python scripts/build_final_ai_evidence.py
```

## Artifact SHA256

| Artifact | SHA256 |
|---|---|
| `templateparser_benchmark_v1.jsonl` | `ed164f47ac4045bc60f5d7f463cab6a128d05aedb84172846a0ac28dee7bc06e` |
| source `TemplateParser_Golden_V5_FINAL.csv` | `55ab1c198a51adcb9bb0ea42274ac2aeb7212565ba7f4b565d87d36c81e67f24` |
| `templateparser_result.json` | `0cb91278b7af0fde61cc4cfa6d4f69b3c2a03b8ef7f29d21cb78934f198fdef3` |
| `frozen_threshold.json` | `75ce2cc33ee77154a99b8bc6d6fe1b7625d572475293d8d555af5e4ed39f2984` |
| `predictions.jsonl` | `5822a514fab3a795706c6b46380afd94ad2951d6950dce0f2bbcff00c1304f45` |
| eval script | `75b0746111a4f499e38cc35e226449d78713f5a60c99c8104209a3d7a5aa8ca5` |
| adapter_model.safetensors | `d18ebf311f6b7f25fb0cbef40bba85dbdfef11318dedd30a8c1fbc7acb728c4f` |
| adapter_config.json | `12dadb18a47397f2170ff34b973b882fb6d2ac9e68584c0855035d802500eb7f` |
