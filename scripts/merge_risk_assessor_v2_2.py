#!/usr/bin/env python3
"""Merge the audited technical corpus into Risk Assessor V2.1 -> V2.2.

WHAT MOVES AND WHAT DOES NOT
----------------------------
V2.1 is frozen and is copied through byte-for-byte; its split assignments are preserved
exactly so V2.2 stays comparable with the benchmark already run against V2.1.

TRAINABLE TARGETS -- the load-bearing decision
----------------------------------------------
The corpus ships claiming four trainable targets. Two are dropped here:

  technical_risk   KEPT.   This is the payload. Its dev F1 on V2.1 was 0.5065, the weakest
                           head, trained on 477 real examples.
  needs_correction KEPT.   Directly observed as RAW vs GOLD, same definition as V2.1.
  asr_risk         MASKED. It equals technical_risk on 3000/3000 rows. Real workshop data
                           couples them on only 73.9%. Merging a perfectly coupled block
                           four times the size of the real one would push the merged
                           correlation to ~93% and teach the ASR head to be a copy.
  abnormal_risk    MASKED. Asserted by the generator, not observed. Its 48% HIGH rate
                           against the real 9.4% would swamp a head that currently works.
  number_risk      MASKED. Already null in the source.
  need_curator     MASKED. Already null: no DeepSeek output was ever run against this text,
                           so the routing bottleneck (477 examples) is NOT relieved here.

Both masks are one-line reversals if a later experiment wants them.

SPLIT
-----
Grouped by technical_term_gold. A term seen in train must not appear in dev, or the dev
score measures memorisation of 148 strings rather than generalisation to unseen jargon.
"""
from __future__ import annotations

import argparse, hashlib, json, sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from freeze_risk_assessor_v2_1 import make_split, rank  # noqa: E402

DATA = ROOT / "Finetune/curator_finetune/data"
V21 = DATA / "risk_assessor_v2_1"
TECH = DATA / "technical_asr_synthetic_v1"
OUT = DATA / "risk_assessor_v2_2"

TRAINABLE = ["technical_risk", "needs_correction"]
SEED = 20260828


def to_v2_record(r: dict[str, Any]) -> dict[str, Any]:
    sid = r["sample_id"]
    return {
        "audio_job_id": None,
        "confidence": None,
        "dataset": "synthetic_technical",
        "deepseek_cleaned": None,
        "end_ms": None,
        "gold_text": r["gold_text"],
        "gold_tier": "synthetic",
        "group_key": f"synthetic_tech:{r['technical_term_gold'] or '(none)'}",
        "label_status": "ACCEPTED",
        "label_status_reasons": r.get("warnings", []),
        "label_teacher": "deterministic_generator",
        "labels": {
            "abnormal_risk": r["labels"]["abnormal_risk"],
            "asr_risk": r["labels"]["asr_risk"],
            "need_curator": None,
            "needs_correction": r["labels"]["needs_correction"],
            "number_risk": None,
            "technical_risk": r["labels"]["technical_risk"],
        },
        "metrics": None,
        "need_curator_source": "not_applicable:synthetic_has_no_deepseek_output",
        "needs_correction_source": f"synthetic:{r['corruption_type']}",
        "next_raw": r.get("next_text_raw") or "",
        "prev_raw": r.get("previous_text_raw") or "",
        "number_category": None,
        "record_id": f"tech:{sid}",
        "register": "meeting_ai_software",
        "segment_id": sid,
        "source": "synthetic_technical_asr_v1",
        "speaker_label": None,
        "start_ms": None,
        "tags": [r["corruption_type"], r["difficulty"]],
        "technical_term_gold": r["technical_term_gold"],
        "synthetic_corruption": r["synthetic_corruption"],
        "text_raw": r["text_raw"],
        "trainable_targets": TRAINABLE,
    }


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev-fraction", type=float, default=0.20)
    ap.add_argument("--min-dev-groups", type=int, default=20)
    a = ap.parse_args()

    old_manifest = json.loads((V21 / "manifest.json").read_text())
    for name, want in old_manifest.get("sha256", {}).items():
        got = sha(V21 / name)
        if got != want:
            print(f"REFUSING: V2.1 {name} sha {got} != frozen {want}", file=sys.stderr)
            return 2
    print("V2.1 integrity verified")

    base = [json.loads(l) for l in (V21 / "all.jsonl").open()]
    tech = [json.loads(l) for l in (TECH / "audited_kept.jsonl").open()]
    print(f"V2.1 {len(base)} records; audited technical {len(tech)} records")

    new = [to_v2_record(r) for r in tech]
    assign = make_split(new, SEED, {"synthetic_technical": a.dev_fraction},
                        {"synthetic_technical": a.min_dev_groups})
    for r in new:
        r["split"] = assign[r["group_key"]]

    merged = base + new
    OUT.mkdir(parents=True, exist_ok=True)
    files = {}
    for split in ("train", "dev"):
        rows = [r for r in merged if r["split"] == split]
        p = OUT / f"{split}.jsonl"
        p.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                             for r in rows), encoding="utf-8")
        files[f"{split}.jsonl"] = sha(p)
        print(f"{split}: {len(rows)}")
    p = OUT / "all.jsonl"
    p.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                         for r in merged), encoding="utf-8")
    files["all.jsonl"] = sha(p)

    tr = {r["group_key"] for r in merged if r["split"] == "train"}
    dv = {r["group_key"] for r in merged if r["split"] == "dev"}
    overlap = tr & dv
    print(f"group overlap train/dev: {len(overlap)}")
    if overlap:
        print("REFUSING: leaking groups", list(overlap)[:5], file=sys.stderr)
        return 3

    def dist(ds, tgt):
        return dict(Counter(r["labels"][tgt] for r in merged
                            if r["dataset"] == ds and tgt in r["trainable_targets"]))

    manifest = {
        "version": "risk_assessor_v2_2",
        "created": datetime.now(timezone.utc).isoformat(),
        "seed": SEED,
        "base": {"version": "risk_assessor_v2_1", "records": len(base),
                 "sha256": old_manifest.get("sha256", {})},
        "added": {
            "source": "technical_asr_synthetic_v1",
            "source_sha256": sha(TECH / "technical_asr_synthetic_v1.jsonl"),
            "submitted": 3000,
            "kept_after_audit": len(new),
            "rejected": 3000 - len(new),
            "trainable_targets": TRAINABLE,
            "masked_targets": ["asr_risk", "abnormal_risk", "number_risk", "need_curator"],
            "mask_rationale": {
                "asr_risk": "equals technical_risk on 3000/3000 rows vs 73.9% in real data",
                "abnormal_risk": "48% HIGH vs 9.4% real; asserted not observed",
                "need_curator": "no DeepSeek output exists for this text",
            },
            "group_by": "technical_term_gold",
        },
        "records": len(merged),
        "counts": {"train": sum(1 for r in merged if r["split"] == "train"),
                   "dev": sum(1 for r in merged if r["split"] == "dev")},
        "trainable_counts": {
            t: sum(1 for r in merged if t in r["trainable_targets"]) for t in
            ("asr_risk", "technical_risk", "number_risk", "abnormal_risk",
             "needs_correction", "need_curator")},
        "technical_risk_dist_new": dist("synthetic_technical", "technical_risk"),
        "sha256": files,
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print("\ntrainable example counts per target:")
    for k, v in manifest["trainable_counts"].items():
        print(f"  {k:18} {v}")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
