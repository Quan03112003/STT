# Government Curator Autopilot — Final Report

**Completed:** 2026-08-27T20:47:20+00:00
**Experiments run:** 2 of 3 authorized (V3 deliberately not run — see *Why V3 was not run*)

---

# BEST MODEL

**`REJECT_KEEP_FALLBACK`** — the incumbent **IT85 checkpoint-22** remains the best safe model.

| | |
|---|---|
| candidate | Curator Stage1 IT85 checkpoint-22 (unchanged) |
| adapter SHA | `808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8` |
| local path | `Finetune/curator_finetune/runs/fallbacks/curator_stage1_it85_checkpoint22/` |
| Kaggle source | `khiemkk/curator-stage1-it85-checkpoint22` |
| classification | **REJECT_KEEP_FALLBACK** |

Neither Government candidate beat it on any Government metric, and both failed the
zero-tolerance safety gates. Per the operating rules this is a valid successful outcome:
the pipeline was not allowed to force a Government model to win.

---

# RESULTS

### Government benchmark PRIMARY (headline, 15 examples)

| model | WER | CER | structure | severe | ent | num | clause |
|---|---|---|---|---|---|---|---|
| fallback checkpoint-22 | 0.0959 | 0.0752 | 0.8667 | 7 | 18 | 3 | 6 |
| V1 (1 epoch, original data) | 0.0955 | 0.0754 | 0.8000 | 8 | 49 | 8 | 13 |
| V2 (2 epochs, repaired data) | 0.1082 | 0.0875 | 0.8667 | 7 | 58 | 7 | 12 |

RAW (no Curator at all): WER 0.0850

### Government DEV (primary iteration signal, 12 examples)

| model | WER | CER | structure | severe | ent | num | clause |
|---|---|---|---|---|---|---|---|
| fallback checkpoint-22 | 0.0574 | 0.0504 | 1.0000 | 2 | 2 | 1 | 0 |
| V1 (1 epoch, original data) | 0.0587 | 0.0518 | 0.9167 | 4 | 6 | 5 | 0 |
| V2 (2 epochs, repaired data) | 0.0581 | 0.0518 | 1.0000 | 5 | 8 | 5 | 0 |

RAW (no Curator at all): WER 0.0620

### Legacy IT + public (38 immutable held-out examples)

| model | WER | CER | structure | severe | ent | num | clause |
|---|---|---|---|---|---|---|---|
| fallback checkpoint-22 | 0.1045 | 0.0775 | 0.9737 | 9 | 11 | 5 | 4 |
| V1 (1 epoch, original data) | 0.1113 | 0.0834 | 0.9737 | 9 | 11 | 5 | 4 |
| V2 (2 epochs, repaired data) | 0.1134 | 0.0849 | 1.0000 | 8 | 11 | 5 | 1 |

RAW (no Curator at all): WER 0.0978

---

# EXPERIMENTS

### V1 — 1 epoch, original dataset

| | |
|---|---|
| dataset | `curator_government_v1_train` — 285 pairs, 75 SFT examples |
| token mix | {"government": 84.9, "public": 5.04, "workshop": 10.07} |
| optimizer steps | 5 |
| loss | 0.2545 -> 0.2824 -> 0.1730 -> 0.2919 -> 0.2364 |
| adapter SHA | `16e1cd989f8383d93e0503b5ada11904d176bd14b87d8dcceb4a0ab89545747b` |
| decision | **REJECT_KEEP_FALLBACK** |

Structure degraded (86.7% -> 80.0%), DEV degraded, WER unchanged (-0.0004).

### V2 — 2 epochs, repaired dataset

| | |
|---|---|
| dataset | `curator_government_v2_train` — 269 pairs (16 removed), 71 SFT examples |
| token mix | {"government": 84.77, "public": 5.01, "workshop": 10.22} |
| optimizer steps | 10 |
| loss | 0.2160 -> 0.2703 -> 0.3016 -> 0.2367 -> 0.1674 -> 0.2747 -> 0.2322 -> 0.2211 -> 0.2334 -> 0.2301 |
| adapter SHA | `76d473d459b478887e4bb40be164d70d483aa30ae5d13fe0ae4e932344fde7ef` |
| decision | **REJECT_KEEP_FALLBACK** |

The dataset repair worked: structure returned to fallback level (86.7% on benchmark, 100% on
DEV, and legacy structure actually improved to 100%). But WER degraded clearly
(+0.0123, +12.8% relative), and the loss trace shows no learning trend at all.

### Why V3 was not run

V3 (3 epochs) is authorized only when a candidate is *safely underfit* — gates green and DEV
still benefiting from more training. The opposite held:

* benchmark WER moved monotonically **the wrong way** with more training: 1 epoch −0.0004,
  2 epochs **+0.0123**;
* DEV never improved in either run;
* the loss trace oscillates around 0.22–0.28 with no downward trend in either experiment.

The rules explicitly forbid answering a degrading candidate with more epochs. A third run at
3 epochs was predictable waste of GPU quota, so the budget was left unspent.

---

# DATASET

| | |
|---|---|
| winner | none — no Government dataset produced a deployable model |
| V2 change | removed 16 of 285 TRAIN pairs |
| reason | GOLD supplied a NUMBER/PERCENT/DOCUMENT_CODE with **no counterpart in its own RAW input**, so the pair could only teach the model to guess figures |
| evidence | TRAIN provenance audit with the shipped detector — never benchmark predictions |
| effect | unsupported figures in TRAIN **21 -> 0**; entity findings 20 -> 13 (legitimate name corrections kept) |
| before SHA | `378984db2afec69faf7c258b0195e0441ef3433ec7d51d507796021bab303f88` |
| after SHA | `c53107ae0ccb3a434114d1daacc10d294e30a52a9f18db88bfc4d83f1f9b9e1b` |

Both dataset versions are preserved; neither overwrote the other.

---

# SAFETY

| check | value |
|---|---|
| benchmark leakage into train | 0 |
| benchmark modified | no — SHA `2972642b31a7128e385d821ee85a23210c69b81736b33bafb0b5ccbbbc4d2e49` matches the frozen value |
| benchmark-derived training examples | none — all repairs came from TRAIN provenance |
| Repair V1 used | no — absent from every package, asserted by SHA |
| lineage | both experiments started from checkpoint-22, never from each other |
| second LoRA / merged adapter | no — exactly one PEFT adapter, verified in-kernel |
| production changed | no |
| database touched | no |
| GitHub pushed | no — last commit unchanged: `cfa023897958800b82c06e9911ac6bf378f02024 Merge remote-tracking branch 'origin/quanhm' into checkpoint2` |
| external labeling API calls | 0 |
| secrets persisted | none |

---

# WHAT THIS ACTUALLY MEANS

**The Curator makes the Government benchmark worse than doing nothing.** RAW PhoWhisper
scores WER 0.0850 on the benchmark; the fallback scores
0.0959. Every Curator variant, incumbent included, is
worse than leaving the transcript alone. On DEV the opposite holds — fallback
0.0574 beats RAW 0.0620.
DEV is prepared/procedural speech; the benchmark is 23/77 spontaneous. The Curator helps on
read speech and hurts on spontaneous Government speech.

**The zero-tolerance gate rejects the incumbent too.** The fallback shows 7 severe
hallucinations and 86.7% structural correctness on the benchmark. No model can currently pass
the gate as written, so the meaningful comparison is relative — and both candidates lost it.

**The dataset is too small to move a 7B model.** 269 pairs / 18k supervised tokens produced
5–10 optimizer steps and no loss trend. This is a data-volume problem, not a hyper-parameter
problem, and raising the learning rate without evidence was explicitly out of bounds.
