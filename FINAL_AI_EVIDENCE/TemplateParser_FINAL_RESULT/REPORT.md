# TemplateParser V5 — Evaluation Contract Repair & Benchmark

**Contract:** `templateparser_v5_contract_v1` · **Run:** 2026-08-29 · **Mode:** inference only
(nothing retrained, redeployed or modified in production)

---

## 1. Verdict up front

The previous audit's diagnosis was **half right**. There *is* a label-space mismatch, but it is
not symmetric: **the Golden set was never wrong.** Every non-empty `gold_field_key` in TRAIN,
DEV *and* GOLDEN is a member of `V5_FIELD_REGISTRY.csv` — zero out-of-registry values in all
three splits. There was no Golden-side taxonomy to repair.

The divergence is entirely on the model side: **checkpoint-77 does not implement the V5 label
contract at all.** No alias table was created, because none is derivable and none would be
honest.

| Benchmark status | **DEVELOPMENT_ONLY** |
|---|---|
| Contract conformance of deployed model (`field_key`) | **0 / 33 (0.0 %)** |
| Fully-correct rows | **0 / 34 (0.0 %)** |

---

## 2. Canonical contract (Step 2)

Established from artefacts that predate the deployment; **not** from model output.

| Space | Canonical vocabulary | Evidence |
|---|---|---|
| `is_placeholder` | `true` / `false` | production Pydantic `bool`; all three splits |
| `field_key` | **36** Vietnamese snake_case keys (35 `KNOWN35` + 1 `OPENWORLD` = `nguoi_lap_bien_ban`) | `V5_FIELD_REGISTRY.csv`; `src/services/minutes_field_resolver.py:58`; `docs/CODEX_PLAN.md:896` ("ánh xạ sang `field_key` chuẩn") |
| `field_type` | `text`, `date`, `currency`, `number` | `src/services/modal_templateparser_v5.py` `Literal[...]`; `src/modal/templateparser_v5.py` `_ALLOWED_FIELD_TYPES`; `V5_FIELD_REGISTRY.csv` uses exactly this set |
| `person_role` | 12 values incl. `MEETING_CHAIR`, `MINUTES_RECORDER`, `DOCUMENT_AUTHOR`, `NONE`, `UNKNOWN` | `V5_ROLE_DISTRIBUTION.json`; production `ROLE_ALIASES` normalises *onto* this vocabulary |

`field_type` is not labelled in any split (no `gold_field_type` column exists). Canonical gold
`field_type` is **derived deterministically** from `V5_FIELD_REGISTRY.csv[field_key].field_type`,
and that derivation is recorded per row in `mapping_applied`.

Full per-value census (training / dev / gold / production occurrences, aliases, evidence) is in
`label_contract.json → vocabulary_census`.

### Aliases created

* `field_key`: **0.** Gold is already canonical.
* `person_role`: **4**, and only the ones production source code already implements —
  `MEETING_SECRETARY`/`MINUTES_TAKER` → `MINUTES_RECORDER`, `AUTHOR`/`MEETING_MINUTES_AUTHOR` →
  `DOCUMENT_AUTHOR` (`src/services/modal_templateparser_v5.py:ROLE_ALIASES`).
* `field_type`: **0.** `date_time` is deliberately *not* mapped to `date`.

### Why `ngay_hop → meeting_date` was rejected

The model's English space is not a renaming of the canonical one. Measured on this benchmark it
is **neither injective nor functional**:

* `meeting_date` was emitted for both `ngay_hop` **and** `ten_cong_ty`
* `person_name` for both `chuc_vu` **and** `nguoi_lap_bien_ban`
* `date` for both `ngay_hop` **and** `ngay_thang`
* `so_luong` drew **4 distinct** English keys across its 4 rows

Any alias table would have to be fitted to the evaluation set — i.e. renaming until the score
improves. All 21 observed English keys and 6 English roles are listed in
`label_contract.json → unresolved`.

---

## 3. `map_gold_to_scanner.py` (Step 3)

* **Purpose:** re-anchor pre-existing gold *labels* onto real production-scanner *hits*, so that
  model inputs come from the live `placeholder_scanner.py` rather than from a hand-built file.
* **Direction:** gold labels → scanner rows. It carries `gold_is_placeholder`, `gold_field_key`,
  `gold_field_type`; all four input fields come from the scanner.
* **It is not a taxonomy map.** It never rewrites a label value — there is no vocabulary
  translation anywhere in it. It is irrelevant to the field_key mismatch.
* **Deterministic:** yes. Key is `context_before` (+ exact `raw`), never row order. Three rules,
  in order: `EXACT_CONTEXT_BEFORE` → `SUFFIX_CONTEXT_BEFORE` → `GROUP_UNIFORM_LABEL`.
* **Collisions:** structurally impossible for labels. A gold row is accepted only on a unique
  match; the one many-to-many rule (`GROUP_UNIFORM_LABEL`) fires only when every candidate in the
  group carries a single label, so the assignment cannot change any label. Everything else is
  written to a diagnostics file as `AMBIGUOUS` / `NO_MATCH` / `NO_SCANNER_HITS`.
* **Was not executed** in this task, and does not need to be: the current splits already carry
  production-scanner inputs (`QWEN_V5_DATA_LOCK.json` passed gate: "100 % model inputs
  production-scanner-derived").

---

## 4. TRAIN / DEV / GOLDEN contract comparison (Step 4)

| | rows | unique `field_key` | outside registry | unique `person_role` |
|---|---|---|---|---|
| TRAIN | 367 | 36 | **0** | 11 |
| DEV | 96 | 21 | **0** | 9 |
| GOLDEN | 34 | 19 | **0** | 7 |
| deployed model output | 34 preds | 21 (English, open) | **21 of 21** | 6 (English, open) |

`field_type` is unlabelled in all three splits.

**TRAIN ≡ DEV ≡ GOLDEN.** The break is only at `TRAIN vs deployed output`.

**Cause: option D (with a dose of C), not A or B.**
Option A (Golden never mapped) is false — Golden is canonical. Option B (training data remapped
later) is false — all three splits are label-identical. What actually happened: checkpoint-77 was
trained on a **different corpus that is not present in either workspace**. Recovered from
`Finetune/templateparser_v5/training_artifacts/`:

```
global_step = 77, max_steps = 77, num_train_epochs = 1
per_device_train_batch_size = 1, gradient_accumulation_steps = 8
=> 77 x 8 ~= 609-616 training examples
```

The V5 set has **367** TRAIN rows (497 merged fingerprints total) — it cannot produce 77 steps at
that batch size. `QWEN_V5_DATA_LOCK.json` independently records `training_launched: false`. And
the deployed prompt in `src/modal/templateparser_v5.py` **enumerates no vocabulary at all**, so
the checkpoint is free to emit an open English label space — which it does.

---

## 5. Data lock (Step 5)

`status: NOT_FROZEN__DATA_GATE_FAILED`, `ready_for_v5_training: false`, `training_launched: false`.

**Gates that failed** (all distribution / coverage / provenance, none about label correctness):

1. negatives are 5/497 (1.01 %), all one letterhead-underscore pattern from 3 documents
2. DOT/ELLIPSIS negatives = 0, though that is the shape the scanner emits most (4535/5455 hits)
3. DEV carries 2 negatives → negative rejection measurable only at 0/50/100 %
4. GOLDEN is 22/34 `SOURCE_DERIVED_RECONSTRUCTION`
5. GOLDEN covers 18/35 `Known35` at median 1 row/field
6. DEV covers 20/35 `Known35` at median 2 rows/field
7. open-world key overlap = 2 across every split pair (Phase 8 disjointness not met)

**Gates that passed:** 100 % production-scanner-derived inputs · **0 unresolved label conflicts**
· **0 fingerprint/model_input/filename/family leakage** · 35/35 `Known35` in TRAIN · role output
schema valid.

**Impact on evaluation:**

| axis | affected? |
|---|---|
| label correctness | **no** — passed gate |
| leakage | **no** — passed gate, reconfirmed independently below |
| provenance | **yes** — 22/34 reconstructions, 0 raw downloaded DOCX |
| distribution | **yes** — 1 negative row; 19/36 keys covered |
| sample count | **yes** — n=34 |
| training readiness only | **no** — the failures reach benchmark strength too |

The 34 rows are **not unusable**. They are too small and too skewed to certify a final accuracy
number, and reconstruction-heavy in provenance.

---

## 6. Leakage (Step 6)

| pair | fingerprint | model_input | filename | template family |
|---|---|---|---|---|
| GOLDEN ↔ TRAIN | 0 | 0 | 0 | 0 |
| GOLDEN ↔ DEV | 0 | 0 | 0 | 0 |
| TRAIN ↔ DEV | 0 | 0 | 0 | 0 |

Normalised visible text: 12 shared `context_before` and 8 shared `previous_line` strings between
GOLDEN and TRAIN. These are generic Vietnamese form boilerplate — `V/v:`, `Số:`,
`Hôm nay, ngày`, `Chủ trì: Ông (bà)`, `Địa điểm cụ thể:` — shared by independent documents.
**Lexical idioms, not repeated samples:** not one full `model_input` or `fingerprint` is shared.
Splits are family-disjoint. No split was modified.

**Caveat that matters:** this covers only the TRAIN/DEV splits beside this GOLDEN file. Leakage
against the corpus that *actually* trained checkpoint-77 **could not be verified** — that corpus
is identified nowhere in either workspace.

---

## 7. Results — deployed checkpoint-77 vs contract v1 (Steps 10–11)

Live Modal `p034-templateparser-v5`, greedy decoding, `max_new_tokens=256`, production client
unmodified. 34 rows, 33 gold-positive, 1 gold-negative.

### Schema validity (independent of semantics)

| | |
|---|---|
| schema-valid rows | **33 / 34 = 97.1 %** |
| violations | 1 × `field_type="date_time"` (outside the production `Literal`) |

### `is_placeholder`

| metric | value |
|---|---|
| accuracy | 0.853 (29 TP, 1 FP, 4 FN, 0 TN) |
| precision | 0.967 |
| recall | 0.879 |
| F1 | **0.921** |

The single negative row was predicted positive → **specificity 0/1**. With one negative, this
number carries no information; it is reported, not relied on.

### `field_key` — 33 applicable rows

| metric | value |
|---|---|
| exact accuracy | **0.000** |
| in-canonical-vocabulary rate | **0.000** |
| macro F1 | undefined (0 predictions land in the canonical space, so every class has precision 0/0) |

Per-class accuracy is 0.0 for all 19 gold classes (`label_contract.json` and
`templateparser_result.json → metrics.field_key.per_class` carry the supports).
Predicted vocabulary: `case_number`, `company_name`, `date`, `document_number`,
`incident_location`, `location`, `meeting_attendee_count`, `meeting_attendees`, `meeting_date`,
`meeting_minutes_attendance`, `meeting_minutes_attendee`, `meeting_president_name`,
`meeting_purpose`, `meeting_topic`, `number_of_participants`, `person_name`, `person_statement`,
`project_manager`, `project_name`, `shareholder_representative`, `total_selected_households`.

### `field_type` — 33 applicable rows (gold derived from registry)

| class | support | correct | accuracy |
|---|---|---|---|
| text | 23 | 22 | 0.957 |
| date | 5 | 4 | 0.800 |
| number | 5 | 3 | 0.600 |
| **overall** | **33** | **29** | **0.879** |

This is the one semantic space where the model *does* share the canonical vocabulary — because
`field_type` is constrained by the server, not learned from V5 data.

### `person_role` — 9 applicable rows (gold role not in `{NONE, UNKNOWN}`)

| metric | value |
|---|---|
| exact accuracy | **0.000** |
| in-canonical-vocabulary rate | 0.333 (3/9 — all of them the literal `NONE`, i.e. wrong anyway) |

Per class: `MEETING_CHAIR` 0/3, `MINUTES_RECORDER` 0/3, `DOCUMENT_AUTHOR` 0/1,
`PARTY_A_REPRESENTATIVE` 0/1, `PARTY_B_REPRESENTATIVE` 0/1. Predicted: `PRESIDENT`,
`MEETING_PRESIDENT`, `ATTENDEE`, `MEETING_ATTENDEE`, `SHAREHOLDER`, `NONE`. On 22 of 33 positive
rows the model returned `null` for `person_role` and it was scored as not-emitted (canonical
`NONE` and `UNKNOWN` are distinct labels; an empty emission cannot be assigned to either).

### Row-level

| | |
|---|---|
| **fully_correct_row_rate** | **0 / 34 = 0.000** |

A row is fully correct only when it is schema-valid **and** every applicable field
(`is_placeholder`, plus `field_key`, `field_type`, `person_role` where applicable) is exactly
right. Since `field_key` is 0/33, no positive row can qualify; the single negative row is also
wrong. Malformed output is counted, never dropped.

Error histogram: `out_of_contract_field_key` 33 · `out_of_contract_person_role` 6 ·
`wrong_field_type` 4 · `missed_placeholder` 3 · `wrong_person_role` 3 ·
`schema_violation:invalid_json` 1 · `false_placeholder` 1.

---

## 8. Production batch-failure behaviour (reported, never scored)

Scoring used one candidate per RPC so a single bad generation could be attributed instead of
erasing the batch. The **production path was measured separately** in the same run: all 34
candidates in one RPC, exactly as `TemplateParser` calls it.

```
succeeded: false
error: TemplateParser V5 Modal failed: invalid V5 JSON at candidate[12]:
       '{"is_placeholder":true,"field_key":"meeting_time",
         "semantic_group":"temporal_information","field_type":"date_time",
         "person_role":null,"party_role":null}'
rows_lost_to_batch_failure: 34 / 34
```

**One malformed generation destroyed all 34 rows.** This is live production behaviour today, not
a harness artefact.

---

## 9. Benchmark validity decision (Step 12)

### `DEVELOPMENT_ONLY`

Not `INVALID`: labels are canonical and conflict-free, inputs are production-scanner-derived,
there is no instance leakage against TRAIN/DEV, and `MODEL_MANIFEST.json` records that
checkpoint-77 was "Selected by DEV before final Golden evaluation" — so **GOLDEN was not consumed
for model selection** (`VALID_BUT_PREVIOUSLY_CONSUMED` does not apply).

Not `VALID_FINAL`, on four independent grounds:

1. **n = 34 with exactly one negative row.** Specificity and the whole V4 false-positive failure
   mode are unmeasurable.
2. **22/34 rows are `SOURCE_DERIVED_RECONSTRUCTION`**, not real downloaded documents.
3. **Coverage is 19 of 36 canonical keys at ~1 row/key.** Per-class numbers carry no weight.
4. **Leakage against checkpoint-77's real training corpus cannot be excluded** — that corpus is
   unidentified.

It *is* valid for what it was used for here: measuring **contract conformance** and **schema
reliability** of the deployed canary. Those two findings do not depend on sample size, because
they are not close calls — 0/33 and a total batch failure.

---

## 10. Production defects found (reported, not fixed)

| # | Defect | Location | Proposed fix (NOT applied) |
|---|---|---|---|
| 1 | **Batch-killing validation.** One schema-invalid generation raises for the whole micro-batch; with `TEMPLATE_PARSER_FALLBACK_DEEPSEEK=false` it propagates and the entire template parse fails. Measured live: 34/34 rows lost. | `src/modal/templateparser_v5.py` `predict_candidates` | Return a per-row error sentinel instead of raising, and let the caller decide. Isolate the failed row, keep the other 33. |
| 2 | **`field_type="date_time"` emitted.** Outside `Literal["text","date","currency","number"]`. | checkpoint-77 generation; rejected in `_normalise_model_response` | Do **not** silently coerce to `date` — that hides the defect. Constrain generation, or record the violation and fall back per row. |
| 3 | **Deployed model does not implement the documented `field_key` contract.** It emits an open English vocabulary with no registry, so `src/services/minutes_field_resolver.py` and `minutes_template_builder.py` — which key off `ngay_hop`, `dia_diem`, … — cannot resolve anything the canary returns. 0/33 conformance. | checkpoint-77 vs `V5_FIELD_REGISTRY.csv` | Either keep `TEMPLATE_PARSER_BACKEND=deepseek`, or train a checkpoint on the V5 contract. Not a code fix. |
| 4 | **Prompt enumerates no vocabulary.** `PROMPT` in `src/modal/templateparser_v5.py` asks for `field_key` with no allowed list, guaranteeing open-vocabulary drift. | `src/modal/templateparser_v5.py` | Enumerate the 36 registry keys in the prompt (changes frozen checkpoint-77 semantics — needs its own evaluation). |
| 5 | **`MODEL_MANIFEST.json` does not identify the training corpus.** Makes leakage unverifiable for the deployed model. | `Finetune/templateparser_v5/MODEL_MANIFEST.json` | Add `training_data` with path + sha256. |

Per repair-scope instruction: none of the above was applied. `src/modal/templateparser_v5.py`,
the validator, the Modal deployment, the checkpoint, the training data and the original Golden
CSV are all untouched.

---

## 11. Files

**Created** (all new; nothing overwritten except this bundle's own prior contents, backed up to
`_superseded_2026-08-29_run1/`):

| File | Purpose |
|---|---|
| `label_contract.json` | frozen canonical vocabulary + census + alias evidence + unresolved |
| `templateparser_benchmark_v1.jsonl` | 34 rows, each with `gold_original`, `gold_canonical`, `mapping_applied`, `applicability` |
| `predictions.jsonl` | per row: input, both golds, prediction, `schema_valid`, per-field correctness, conformance |
| `errors.jsonl` | the 34 rows with at least one error, with `error_reasons` |
| `templateparser_result.json` | full result record |
| `frozen_threshold.json` | `applicable: false` — verified, not assumed |
| `_raw_eval_contract_v1.json` | raw harness output |
| `REPORT.md` | this file |
| `scripts/build_templateparser_label_contract.py` | contract + benchmark builder |
| `scripts/eval_templateparser_v5_contract_v1.py` | evaluation harness |
| `scripts/build_templateparser_final_result.py` | bundle assembler |

**Not modified:** `TemplateParser_Golden_V5_FINAL.csv` (sha256 unchanged, matches
`QWEN_V5_DATA_LOCK.json`), TRAIN/DEV splits, `src/modal/templateparser_v5.py`,
`src/services/modal_templateparser_v5.py`, the Modal deployment, the checkpoint.

---

## 12. SHA256 (Step 14)

```
55ab1c198a51adcb9bb0ea42274ac2aeb7212565ba7f4b565d87d36c81e67f24  TemplateParser_Golden_V5_FINAL.csv  (ORIGINAL, unmodified)
be01868cbfe6a5b6181567c5e4246b688b492bdff634c72a9686253d8ffce108  V5_FIELD_REGISTRY.csv
80e249737f7d816cebe49756b668a145cbda23e6f0fd0dc2683af53eca6ffc00  QWEN_V5_DATA_LOCK.json
7b502f20ef9f17d6a146a6bc3b1533a5b190a411891bd706f17949b7a42d7609  templateparser_benchmark_v1.jsonl
8eeb14697a2c084209af5eb4e0a80807eb3584655713532a6603b50c90b448c9  label_contract.json
3ac4f571efb32420c9263510d19bd9b51e4be5c93cf087d3bdf30ef0d6430591  predictions.jsonl
0da011783e383b97524c06c02508bf2d6bc604b178086d1203cbda2114e1565b  errors.jsonl
97aba9bde4bb0a088a4689da98fb296943d4a57721caf9562dc70607e349f6b8  scripts/build_templateparser_label_contract.py
b44cc48c3387b5180a01c427ca3670673bc5ca28086dafa4bc49f117afa528f4  scripts/eval_templateparser_v5_contract_v1.py
d18ebf311f6b7f25fb0cbef40bba85dbdfef11318dedd30a8c1fbc7acb728c4f  adapter_model.safetensors   (checkpoint-77, local)
12dadb18a47397f2170ff34b973b882fb6d2ac9e68584c0855035d802500eb7f  adapter_config.json         (checkpoint-77, local)
```

`templateparser_result.json` and this `REPORT.md` are excluded from the list because each embeds
it; hash them after the fact if a chain-of-custody record is needed.

---

## 13. Recommended next action

**Do not promote checkpoint-77.** It is a canary that does not implement the contract its own
downstream consumers require — the resolvers key off `ngay_hop`/`dia_diem`, and the canary emits
`meeting_date`/`location`. Keep `TEMPLATE_PARSER_BACKEND=deepseek` in production.

In order:

1. **Fix the batch-killing failure** (defect 1). It is independent of every model question and is
   the highest-severity live risk: one bad generation loses an entire document parse today.
2. **Identify checkpoint-77's training corpus** and record it in `MODEL_MANIFEST.json`. Until
   then no benchmark against it can be certified leakage-free.
3. **Clear the data-lock gates before any V5 training run** — the negatives are the blocker:
   ~5 % negatives including DOT/ELLIPSIS shapes, and enough DEV negatives to make rejection
   measurable. Only then does `ready_for_v5_training` mean anything.
4. **Enlarge GOLDEN** to promote it past `DEVELOPMENT_ONLY`: more real (non-reconstructed)
   documents, a meaningful negative count, ≥3–5 rows per canonical key, and a recorded
   second-annotator agreement figure.
5. Only after 1–4: train on the V5 contract and re-run
   `scripts/eval_templateparser_v5_contract_v1.py` unchanged. The harness and the contract are
   now frozen, so the next number will be comparable to this one.
