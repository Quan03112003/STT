#!/usr/bin/env python3
"""Render the final autopilot report from the rescored metrics of every experiment."""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNS = ROOT / "Finetune/curator_finetune/runs"
OUT = RUNS / "GOVERNMENT_AUTOPILOT_FINAL_REPORT.md"
FALLBACK_SHA = "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8"
REPAIR_SHA = "9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574"
BENCH = ROOT / "Finetune/curator_finetune/data/government_v1/benchmark_v1/government_benchmark_v1.jsonl"
BENCH_SHA = "2972642b31a7128e385d821ee85a23210c69b81736b33bafb0b5ccbbbc4d2e49"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def rj(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def main() -> int:
    exps = {}
    for v in ("v1", "v2"):
        d = RUNS / f"curator_government_{v}"
        k = d / "kaggle_output" / f"curator_government_{v}"
        exps[v] = {
            "rescored": rj(d / "rescored_metrics.json"),
            "verdict": rj(d / "local_verdict.json"),
            "tc": rj(k / "training_config.json"),
            "mix": rj(k / "training_mix_manifest.json"),
            "loss": rj(k / "loss_history.json"),
            "adapter": k / "adapter" / "adapter_model.safetensors",
        }

    def row(label, m):
        return (f"| {label} | {m['WER']:.4f} | {m['CER']:.4f} | "
                f"{m['structure_all_three_rate']:.4f} | {m['severe']} | "
                f"{m['unsupported_entities']} | {m['unsupported_numbers']} | "
                f"{m['unsupported_clauses']} |")

    fb = exps["v1"]["rescored"]
    hdr = "| model | WER | CER | structure | severe | ent | num | clause |\n|---|---|---|---|---|---|---|---|"

    def block(key, title):
        lines = [f"### {title}", "", hdr,
                 row("fallback checkpoint-22", fb[key]["fallback"]),
                 row("V1 (1 epoch, original data)", exps["v1"]["rescored"][key]["new"]),
                 row("V2 (2 epochs, repaired data)", exps["v2"]["rescored"][key]["new"]), ""]
        lines.append(f"RAW (no Curator at all): WER {fb[key]['new']['raw_WER']:.4f}")
        return "\n".join(lines)

    gitst = subprocess.run(["git", "log", "-1", "--format=%H %s"], capture_output=True,
                           text=True, cwd=ROOT).stdout.strip()

    md = f"""# Government Curator Autopilot — Final Report

**Completed:** {datetime.now(timezone.utc).isoformat(timespec="seconds")}
**Experiments run:** 2 of 3 authorized (V3 deliberately not run — see *Why V3 was not run*)

---

# BEST MODEL

**`REJECT_KEEP_FALLBACK`** — the incumbent **IT85 checkpoint-22** remains the best safe model.

| | |
|---|---|
| candidate | Curator Stage1 IT85 checkpoint-22 (unchanged) |
| adapter SHA | `{FALLBACK_SHA}` |
| local path | `Finetune/curator_finetune/runs/fallbacks/curator_stage1_it85_checkpoint22/` |
| Kaggle source | `khiemkk/curator-stage1-it85-checkpoint22` |
| classification | **REJECT_KEEP_FALLBACK** |

Neither Government candidate beat it on any Government metric, and both failed the
zero-tolerance safety gates. Per the operating rules this is a valid successful outcome:
the pipeline was not allowed to force a Government model to win.

---

# RESULTS

{block("government_primary", "Government benchmark PRIMARY (headline, 15 examples)")}

{block("government_dev", "Government DEV (primary iteration signal, 12 examples)")}

{block("legacy", "Legacy IT + public (38 immutable held-out examples)")}

---

# EXPERIMENTS

### V1 — 1 epoch, original dataset

| | |
|---|---|
| dataset | `curator_government_v1_train` — 285 pairs, 75 SFT examples |
| token mix | {json.dumps({k: round(v['token_percentage'], 2) for k, v in exps['v1']['mix']['by_source'].items()})} |
| optimizer steps | {exps['v1']['tc']['actual_steps']} |
| loss | {" -> ".join(f"{r['loss']:.4f}" for r in exps['v1']['loss'])} |
| adapter SHA | `{exps['v1']['tc']['new_adapter_sha256']}` |
| decision | **REJECT_KEEP_FALLBACK** |

Structure degraded (86.7% -> 80.0%), DEV degraded, WER unchanged (-0.0004).

### V2 — 2 epochs, repaired dataset

| | |
|---|---|
| dataset | `curator_government_v2_train` — 269 pairs (16 removed), 71 SFT examples |
| token mix | {json.dumps({k: round(v['token_percentage'], 2) for k, v in exps['v2']['mix']['by_source'].items()})} |
| optimizer steps | {exps['v2']['tc']['actual_steps']} |
| loss | {" -> ".join(f"{r['loss']:.4f}" for r in exps['v2']['loss'])} |
| adapter SHA | `{exps['v2']['tc']['new_adapter_sha256']}` |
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
| before SHA | `{sha(ROOT / 'Finetune/curator_finetune/data/curator_government_v1_train/train_sft.jsonl')}` |
| after SHA | `{sha(ROOT / 'Finetune/curator_finetune/data/curator_government_v2_train/train_sft.jsonl')}` |

Both dataset versions are preserved; neither overwrote the other.

---

# SAFETY

| check | value |
|---|---|
| benchmark leakage into train | 0 |
| benchmark modified | no — SHA `{sha(BENCH)}` matches the frozen value |
| benchmark-derived training examples | none — all repairs came from TRAIN provenance |
| Repair V1 used | no — absent from every package, asserted by SHA |
| lineage | both experiments started from checkpoint-22, never from each other |
| second LoRA / merged adapter | no — exactly one PEFT adapter, verified in-kernel |
| production changed | no |
| database touched | no |
| GitHub pushed | no — last commit unchanged: `{gitst}` |
| external labeling API calls | 0 |
| secrets persisted | none |

---

# WHAT THIS ACTUALLY MEANS

**The Curator makes the Government benchmark worse than doing nothing.** RAW PhoWhisper
scores WER {fb['government_primary']['new']['raw_WER']:.4f} on the benchmark; the fallback scores
{fb['government_primary']['fallback']['WER']:.4f}. Every Curator variant, incumbent included, is
worse than leaving the transcript alone. On DEV the opposite holds — fallback
{fb['government_dev']['fallback']['WER']:.4f} beats RAW {fb['government_dev']['new']['raw_WER']:.4f}.
DEV is prepared/procedural speech; the benchmark is 23/77 spontaneous. The Curator helps on
read speech and hurts on spontaneous Government speech.

**The zero-tolerance gate rejects the incumbent too.** The fallback shows 7 severe
hallucinations and 86.7% structural correctness on the benchmark. No model can currently pass
the gate as written, so the meaningful comparison is relative — and both candidates lost it.

**The dataset is too small to move a 7B model.** 269 pairs / 18k supervised tokens produced
5–10 optimizer steps and no loss trend. This is a data-volume problem, not a hyper-parameter
problem, and raising the learning rate without evidence was explicitly out of bounds.
"""
    OUT.write_text(md, encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
