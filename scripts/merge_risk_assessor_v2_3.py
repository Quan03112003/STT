#!/usr/bin/env python3

from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "Finetune/curator_finetune/data"

V22 = DATA / "risk_assessor_v2_2"
MEASURED = DATA / "risk_assessor_v2_3_measured"
INPUTS = DATA / "risk_assessor_v2_3_deepseek_inputs"
OUT = DATA / "risk_assessor_v2_3"

SEED = 20260828
FLEURS_DEV_FRACTION = 0.20


def jl(path):
    return [
        json.loads(x)
        for x in path.read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------
# 1. Verify frozen V2.2
# ---------------------------------------------------------
manifest22 = json.loads((V22 / "manifest.json").read_text(encoding="utf-8"))

for name, expected in manifest22.get("sha256", {}).items():
    path = V22 / name
    got = sha(path)

    if got != expected:
        raise SystemExit(
            f"STOP: V2.2 integrity mismatch {name}\n"
            f"expected={expected}\n"
            f"got={got}"
        )

print("V2.2 integrity verified ✅")

base = jl(V22 / "all.jsonl")
new_src = jl(MEASURED / "resolved_labels.jsonl")

assert len(new_src) == 1342


# ---------------------------------------------------------
# 2. Recover production-style prev/next context
# ---------------------------------------------------------
context = {}

for p in (
    INPUTS / "government_train_blocks.jsonl",
    INPUTS / "government_dev_blocks.jsonl",
    INPUTS / "fleurs_blocks.jsonl",
):
    for b in jl(p):
        segs = b["segments"]

        for i, s in enumerate(segs):
            sid = s["source_sample_id"]

            context[sid] = {
                "prev_raw": segs[i - 1]["text_raw"] if i > 0 else "",
                "next_raw": segs[i + 1]["text_raw"] if i + 1 < len(segs) else "",
            }


# ---------------------------------------------------------
# 3. Deterministic FLEURS split
# ---------------------------------------------------------
fleurs_ids = sorted(
    r["sample_id"]
    for r in new_src
    if r["split"] == "fleurs"
)

rng = random.Random(SEED)
rng.shuffle(fleurs_ids)

n_dev = round(len(fleurs_ids) * FLEURS_DEV_FRACTION)

fleurs_dev = set(fleurs_ids[:n_dev])
fleurs_train = set(fleurs_ids[n_dev:])

assert len(fleurs_ids) == 969
assert not (fleurs_dev & fleurs_train)


# ---------------------------------------------------------
# 4. Convert measured rows to V2 schema
# ---------------------------------------------------------
new = []

for r in new_src:
    original_split = r["split"]
    sid = r["sample_id"]

    if original_split == "government_train":
        split = "train"
        dataset = "government_measured"
        group_key = f"government:{r['source_id']}"
        source = "government_gold_stage_c_train"

    elif original_split == "government_dev":
        split = "dev"
        dataset = "government_measured"
        group_key = f"government:{r['source_id']}"
        source = "government_gold_stage_c_dev"

    elif original_split == "fleurs":
        split = "dev" if sid in fleurs_dev else "train"
        dataset = "fleurs_measured"
        group_key = f"fleurs:{sid}"
        source = "fleurs_public_v1_accepted"

    else:
        raise RuntimeError(f"Unknown split: {original_split}")

    labels = r["labels"]

    trainable = []

    if labels.get("needs_correction") in ("YES", "NO"):
        trainable.append("needs_correction")

    if labels.get("need_curator") in ("YES", "NO"):
        trainable.append("need_curator")

    c = context.get(sid, {})

    row = {
        "audio_job_id": (
            r["source_id"]
            if original_split.startswith("government")
            else None
        ),

        "confidence": r.get("confidence"),

        "dataset": dataset,

        "deepseek_cleaned": r["deepseek_cleaned"],

        "end_ms": None,

        "gold_text": r["text_gold"],

        "gold_tier": (
            "government_gold_stage_c"
            if original_split.startswith("government")
            else "official_public_reference"
        ),

        "group_key": group_key,

        "label_status": (
            "ACCEPTED"
            if len(trainable) == 2
            else "PARTIAL"
        ),

        "label_status_reasons": (
            []
            if len(trainable) == 2
            else ["one_or_more_targets_unresolved"]
        ),

        "label_teacher": "objective_metrics+deepseek_arbitration",

        "labels": {
            "abnormal_risk": None,
            "asr_risk": None,
            "need_curator": labels.get("need_curator"),
            "needs_correction": labels.get("needs_correction"),
            "number_risk": None,
            "technical_risk": None,
        },

        "metrics": r["metrics"],

        "need_curator_source": r["need_curator_source"],

        "needs_correction_source": r["needs_correction_source"],

        "next_raw": c.get("next_raw", ""),

        "prev_raw": c.get("prev_raw", ""),

        "number_category": None,

        "record_id": f"measured:{original_split}:{sid}",

        "register": (
            "government"
            if original_split.startswith("government")
            else "read_speech"
        ),

        "segment_id": sid,

        "source": source,

        "speaker_label": None,

        "start_ms": None,

        "tags": [
            "real_measured",
            original_split,
            r.get("deepseek_status", "deepseek_success"),
        ],

        "technical_term_gold": None,

        "synthetic_corruption": None,

        "text_raw": r["text_raw"],

        "trainable_targets": trainable,

        "split": split,
    }

    new.append(row)


# ---------------------------------------------------------
# 5. Safety checks
# ---------------------------------------------------------
assert len(new) == 1342

record_ids = [r["record_id"] for r in new]
assert len(record_ids) == len(set(record_ids)), "duplicate new record_id"

base_ids = {r["record_id"] for r in base}
assert not (base_ids & set(record_ids)), "V2.2/V2.3 record collision"

assert sum(r["split"] == "train" for r in new if r["dataset"] == "government_measured") == 285
assert sum(r["split"] == "dev" for r in new if r["dataset"] == "government_measured") == 88

assert sum(r["split"] == "train" for r in new if r["dataset"] == "fleurs_measured") == 775
assert sum(r["split"] == "dev" for r in new if r["dataset"] == "fleurs_measured") == 194


# ---------------------------------------------------------
# 6. Merge
# ---------------------------------------------------------
merged = base + new

OUT.mkdir(parents=True, exist_ok=True)

files = {}

for split in ("train", "dev"):
    rows = [r for r in merged if r["split"] == split]

    p = OUT / f"{split}.jsonl"

    p.write_text(
        "".join(
            json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
            for r in rows
        ),
        encoding="utf-8",
    )

    files[p.name] = sha(p)

p = OUT / "all.jsonl"

p.write_text(
    "".join(
        json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
        for r in merged
    ),
    encoding="utf-8",
)

files[p.name] = sha(p)


# ---------------------------------------------------------
# 7. Leakage checks
# ---------------------------------------------------------
train_groups = {
    r["group_key"]
    for r in merged
    if r["split"] == "train"
}

dev_groups = {
    r["group_key"]
    for r in merged
    if r["split"] == "dev"
}

overlap = train_groups & dev_groups

if overlap:
    print("LEAKING GROUPS:", list(overlap)[:20])
    raise SystemExit("STOP: train/dev group leakage")


# ---------------------------------------------------------
# 8. Manifest
# ---------------------------------------------------------
HEADS = (
    "asr_risk",
    "technical_risk",
    "number_risk",
    "abnormal_risk",
    "needs_correction",
    "need_curator",
)

def trainable_count(rows, target):
    return sum(
        target in r.get("trainable_targets", [])
        for r in rows
    )


manifest = {
    "version": "risk_assessor_v2_3",

    "created": datetime.now(timezone.utc).isoformat(),

    "seed": SEED,

    "base": {
        "version": "risk_assessor_v2_2",
        "records": len(base),
        "manifest_sha256": sha(V22 / "manifest.json"),
    },

    "added": {
        "records": len(new),

        "government_train": 285,
        "government_dev": 88,

        "fleurs": {
            "records": 969,
            "train": len(fleurs_train),
            "dev": len(fleurs_dev),
            "split_seed": SEED,
        },

        "measured_source_sha256": sha(
            MEASURED / "resolved_labels.jsonl"
        ),

        "trainable_targets": [
            "needs_correction",
            "need_curator",
        ],

        "masked_targets": [
            "asr_risk",
            "technical_risk",
            "number_risk",
            "abnormal_risk",
        ],

        "partial_rows": sum(
            r["label_status"] == "PARTIAL"
            for r in new
        ),
    },

    "records": len(merged),

    "counts": {
        "train": sum(r["split"] == "train" for r in merged),
        "dev": sum(r["split"] == "dev" for r in merged),
    },

    "trainable_counts": {
        h: trainable_count(merged, h)
        for h in HEADS
    },

    "new_need_curator_dist": dict(
        Counter(
            r["labels"]["need_curator"]
            for r in new
            if "need_curator" in r["trainable_targets"]
        )
    ),

    "new_needs_correction_dist": dict(
        Counter(
            r["labels"]["needs_correction"]
            for r in new
            if "needs_correction" in r["trainable_targets"]
        )
    ),

    "new_need_curator_by_split": {
        split: dict(
            Counter(
                r["labels"]["need_curator"]
                for r in new
                if r["split"] == split
                and "need_curator" in r["trainable_targets"]
            )
        )
        for split in ("train", "dev")
    },

    "group_overlap_train_dev": len(overlap),

    "sha256": files,
}

(OUT / "manifest.json").write_text(
    json.dumps(
        manifest,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ) + "\n",
    encoding="utf-8",
)


# ---------------------------------------------------------
# Summary
# ---------------------------------------------------------
print("\n=== RISK ASSESSOR V2.3 ===")
print("V2.2 base             :", len(base))
print("new measured          :", len(new))
print("TOTAL                 :", len(merged))
print()
print("train                 :", manifest["counts"]["train"])
print("dev                   :", manifest["counts"]["dev"])
print("group overlap         :", len(overlap))
print()
print("new need_curator      :", manifest["new_need_curator_dist"])
print("new needs_correction  :", manifest["new_needs_correction_dist"])
print()
print("trainable counts:")
for h, n in manifest["trainable_counts"].items():
    print(f"  {h:18} {n}")

print("\nOutput:", OUT)
print("V2.3 MERGE COMPLETE ✅")
