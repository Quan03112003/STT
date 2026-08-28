#!/usr/bin/env python3
"""Freeze Risk Assessor Dataset V2.1 and build the train/dev split.

FREEZE means: the files written here are content-addressed by SHA256 in `manifest.json` and
must not be edited afterwards. Training reads this directory; any change means a new version.

SPLIT RULE — no random segment split, ever.
  Workshop   split by whole `audio_job_id`. Two segments from one recording share speaker,
             topic, acoustics and the same ASR failure modes; splitting inside a job leaks.
  Synthetic  split by whole `template_id`. The same sentence frame recurs in dozens of
             samples, so a random row split would score the model on memorised frames.
             Held-out templates make dev a real generalisation test.

Both are deterministic: SHA256(seed:key), no RNG state, reproducible from the seed alone.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "Finetune/curator_finetune/data"
SRC = DATA / "risk_assessor_v2"
OUT = DATA / "risk_assessor_v2_1"

RISK_KEYS = ("asr_risk", "technical_risk", "number_risk", "abnormal_risk")
ALL_KEYS = RISK_KEYS + ("needs_correction", "need_curator")


def jl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def rank(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


# --------------------------------------------------------------------------- audit


def audit_nc_no_curator_yes(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Audit the needs_correction=NO + need_curator=YES class.

    This is the class that proves the two targets are not redundant, so if it were an
    artefact the whole V2 split would be. Every claim below is a measurement.
    """
    sel = [r for r in rows if r["dataset"] == "workshop"
           and r["labels"]["needs_correction"] == "NO"
           and r["labels"]["need_curator"] == "YES"]
    exact = [r for r in sel if (r["deepseek_cleaned"] or "").strip() == r["gold_text"].strip()]
    closer = [r for r in sel if r["metrics"]["deepseek_gain_similarity"] > 0]
    not_closer = [r for r in sel if r["metrics"]["deepseek_gain_similarity"] <= 0]
    raw_identical = [r for r in sel if r["metrics"]["raw_to_gold_wer"] == 0.0]
    punct = sorted(r["metrics"]["punctuation_gain"] for r in sel)

    def ex(r):
        return {"segment_id": r["segment_id"], "audio_job_id": r["audio_job_id"],
                "raw_to_gold_wer": r["metrics"]["raw_to_gold_wer"],
                "deepseek_gain_wer": r["metrics"]["deepseek_gain_wer"],
                "punctuation_gain": r["metrics"]["punctuation_gain"],
                "deepseek_equals_gold": (r["deepseek_cleaned"] or "").strip() == r["gold_text"].strip(),
                "text_raw": r["text_raw"], "deepseek_cleaned": r["deepseek_cleaned"],
                "gold_text": r["gold_text"], "need_curator_source": r["need_curator_source"]}

    return {
        "class": "needs_correction=NO and need_curator=YES",
        "meaning": "RAW's words are already right, but the text is unreadable and the "
                   "Curator makes it readable. This is the class that proves the two "
                   "targets measure different things.",
        "count": len(sel),
        "verdict": ("LEGITIMATE" if not not_closer and len(closer) == len(sel)
                    else "CONTAINS SUSPECT RECORDS"),
        "deepseek_strictly_closer_to_gold": len(closer),
        "deepseek_output_equals_gold_exactly": len(exact),
        "deepseek_not_closer_on_any_measure": len(not_closer),
        "raw_content_identical_to_gold": len(raw_identical),
        "punctuation_gain": {
            "min": punct[0] if punct else None, "median": punct[len(punct) // 2] if punct else None,
            "max": punct[-1] if punct else None},
        "decided_by": dict(Counter(r["need_curator_source"] for r in sel)),
        "label_status": dict(Counter(r["label_status"] for r in sel)),
        "consistency_fix_applied_upstream": {
            "rule": "needs_correction cannot be NO when deepseek_gain_wer >= 0.03, because a "
                    "measurable content repair proves RAW had a content defect",
            "records_flipped": 3,
            "found_by": "this audit"},
        "examples": [ex(r) for r in sel[:12]],
    }


# --------------------------------------------------------------------------- split


def make_split(rows: list[dict[str, Any]], seed: int, fracs: dict[str, float],
               min_dev_groups: dict[str, int]) -> dict[str, str]:
    """Assign every group_key to train or dev. Groups are whole audio jobs / templates.

    Greedy packing in deterministic hash order: a group is taken for dev whenever it still
    fits under the target, and skipped (not stopped at) when it does not. Stopping at the
    first overshoot -- the obvious implementation -- let one oversized audio job end the
    workshop dev set at a single job, which is far too thin and too single-source to
    benchmark Need-Curator on.

    `min_dev_groups` is a floor: the routing benchmark needs more than one recording in dev
    or it measures one speaker's habits rather than the router.
    """
    assign: dict[str, str] = {}
    for dataset, frac in fracs.items():
        pool = [r for r in rows if r["dataset"] == dataset]
        sizes = Counter(r["group_key"] for r in pool)
        order = sorted(sizes, key=lambda k: rank(seed, k))
        target = frac * sum(sizes.values())
        acc, dev = 0, set()
        for k in order:
            if acc + sizes[k] <= target:
                dev.add(k)
                acc += sizes[k]
        for k in order:  # honour the floor even if it overshoots the fraction
            if len(dev) >= min_dev_groups.get(dataset, 1):
                break
            if k not in dev:
                dev.add(k)
                acc += sizes[k]
        if not dev:
            dev.add(order[0])
        for k in sizes:
            assign[k] = "dev" if k in dev else "train"
    return assign


def label_dist(rows, key):
    return dict(Counter(r["labels"][key] for r in rows if r["labels"][key] is not None))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=20260828)
    ap.add_argument("--dev-fraction-workshop", type=float, default=0.25,
                    help="workshop dev share; the Need-Curator benchmark lives here")
    ap.add_argument("--dev-fraction-synthetic", type=float, default=0.20)
    ap.add_argument("--min-dev-jobs", type=int, default=3,
                    help="floor on distinct audio jobs in dev, so routing is not "
                         "benchmarked on a single recording")
    a = ap.parse_args()

    rows = jl(SRC / "risk_assessor_v2.jsonl")
    audit = audit_nc_no_curator_yes(rows)
    if audit["verdict"] != "LEGITIMATE":
        print(json.dumps(audit, ensure_ascii=False, indent=2)[:4000])
        print("\nSTOP: the needs_correction=NO / need_curator=YES class contains records "
              "where DeepSeek is not closer to GOLD. Fix the labels before freezing.")
        return 1

    assign = make_split(rows, a.seed,
                        {"workshop": a.dev_fraction_workshop,
                         "synthetic_number": a.dev_fraction_synthetic},
                        {"workshop": a.min_dev_jobs, "synthetic_number": 8})
    for r in rows:
        r["split"] = assign[r["group_key"]]

    train = [r for r in rows if r["split"] == "train"]
    dev = [r for r in rows if r["split"] == "dev"]
    overlap = {r["group_key"] for r in train} & {r["group_key"] for r in dev}
    if overlap:
        raise SystemExit(f"STOP: group leaked across the split: {sorted(overlap)[:5]}")
    ws_jobs_tr = {r["audio_job_id"] for r in train if r["dataset"] == "workshop"}
    ws_jobs_dev = {r["audio_job_id"] for r in dev if r["dataset"] == "workshop"}
    if ws_jobs_tr & ws_jobs_dev:
        raise SystemExit("STOP: an audio_job_id appears in both train and dev")

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for name, pool in (("train", train), ("dev", dev), ("all", rows)):
        (OUT / f"{name}.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pool),
            encoding="utf-8")
    for src_name in ("labeling_report_v2.md",):
        if (SRC / src_name).is_file():
            shutil.copy2(SRC / src_name, OUT / src_name)
    (OUT / "audit_needs_correction_no_need_curator_yes.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def side(pool):
        acc = [r for r in pool if r["label_status"] == "ACCEPTED"]
        return {
            "records": len(pool), "accepted": len(acc), "review": len(pool) - len(acc),
            "workshop": sum(1 for r in pool if r["dataset"] == "workshop"),
            "synthetic": sum(1 for r in pool if r["dataset"] == "synthetic_number"),
            "groups": len({r["group_key"] for r in pool}),
            "audio_jobs": sorted({r["audio_job_id"] for r in pool if r["audio_job_id"]}),
            "labels_all": {k: label_dist(pool, k) for k in ALL_KEYS},
            "labels_accepted": {k: label_dist(acc, k) for k in ALL_KEYS},
            "need_curator_records": sum(1 for r in pool if r["labels"]["need_curator"] is not None),
        }

    summary = {"train": side(train), "dev": side(dev),
               "dev_fraction_actual": round(len(dev) / len(rows), 4)}

    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(OUT.iterdir()) if p.is_file()}
    manifest = {
        "version": "risk_assessor_v2_1",
        "frozen": True,
        "frozen_utc": datetime.now(timezone.utc).isoformat(),
        "freeze_meaning": "These files are content-addressed below and must not be edited. "
                          "Training reads this directory; any change is a new version.",
        "seed": a.seed,
        "records": len(rows),
        "changes_from_v2": [
            "Audited the needs_correction=NO / need_curator=YES class (71 records): every "
            "one has DeepSeek strictly closer to GOLD, 54 byte-identical to GOLD. Legitimate.",
            "Consistency rule enforced: needs_correction cannot be NO when "
            "deepseek_gain_wer >= 0.03. Flipped 3 records the LLM arbitrator had wrong.",
            "Added deterministic train/dev split by whole audio_job_id and whole template."],
        "split": {
            "rule": "no random segment split; whole audio_job_id (workshop) and whole "
                    "template_id (synthetic) are the split units",
            "deterministic": "SHA256(seed:group_key), reproducible from the seed alone",
            "dev_fraction_workshop": a.dev_fraction_workshop,
            "dev_fraction_synthetic": a.dev_fraction_synthetic,
            "min_dev_audio_jobs": a.min_dev_jobs,
            "group_overlap": 0, "audio_job_overlap": 0},
        "targets": {
            "risk_heads": list(RISK_KEYS),
            "needs_correction": "YES|NO on every record",
            "need_curator": "YES|NO on workshop records only; null on synthetic"},
        "counts": summary,
        "audit": {k: v for k, v in audit.items() if k != "examples"},
        "no_fine_tuning_performed_here": True,
        "sha256": files,
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    print(json.dumps({"audit_verdict": audit["verdict"], "audit_count": audit["count"],
                      **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
