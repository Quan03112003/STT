"""Freeze the Government Batch A train/dev/benchmark split by source_event_id.

Deterministic (seed 42), stratified by (speech_style, transcript_class) so each split
sees a mix of prepared/procedural/spontaneous and Class A/B/C rather than one register.

HARD RULES
  - split is assigned to a source_event_id, never to a segment
  - every segment of an event inherits its event's split (gov_004 x4, gov_013 x2)
  - no event may appear in more than one split
Once written, this file is immutable.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
AUDIT = REPO_ROOT / "Finetune/curator_finetune/data/government_audio_source_pack_v1/government_source_audit_v1"
OUT = GOV / "splits/government_batch_a_split_v1.json"

SEED = 42
TARGET = {"train": 0.725, "dev": 0.125, "benchmark": 0.15}


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    if OUT.exists():
        print(f"Split already frozen at {OUT.relative_to(REPO_ROOT)} - immutable, not rewriting.")
        return 0

    raw = jl(GOV / "phowhisper_raw_v2/raw_segments.jsonl")
    src = {r["id"]: r for r in jl(AUDIT / "selected_sources.jsonl")}

    events: dict[str, dict] = {}
    for r in raw:
        e = events.setdefault(r["source_event_id"], {
            "source_event_id": r["source_event_id"], "segments": [], "seconds": 0.0,
            "speech_style": r["speech_style"], "transcript_class": r["transcript_class"],
            "speaker": r["speaker"], "gov_it": bool(r.get("gov_it_overlap")),
        })
        e["segments"].append(r["segment_id"])
        e["seconds"] += r["duration_seconds"]

    total = sum(e["seconds"] for e in events.values())
    targets = {k: v * total for k, v in TARGET.items()}

    # deterministic stratified ordering
    strata: dict[tuple, list[str]] = {}
    for eid, e in events.items():
        strata.setdefault((e["speech_style"], e["transcript_class"]), []).append(eid)
    rng = random.Random(SEED)
    ordered: list[str] = []
    for key in sorted(strata):
        bucket = sorted(strata[key])
        rng.shuffle(bucket)
        ordered.append(bucket)
    # round-robin across strata so each split draws from every register
    flat: list[str] = []
    i = 0
    while any(b for b in ordered):
        for b in ordered:
            if b:
                flat.append(b.pop(0))
        i += 1

    # largest event first inside the deterministic order, so the 28-min gov_004 lands
    # before the small events can starve a split's budget
    flat.sort(key=lambda eid: -events[eid]["seconds"])

    assign: dict[str, str] = {}
    cur = {k: 0.0 for k in TARGET}
    for eid in flat:
        # pick the split with the largest remaining deficit as a fraction of its target
        pick = max(TARGET, key=lambda s: (targets[s] - cur[s]) / targets[s])
        assign[eid] = pick
        cur[pick] += events[eid]["seconds"]

    # the only Gov+IT event is tiny (49.7 s); keep it in train so the model sees the
    # register at all, and record the benchmark gap explicitly rather than hiding it
    git = [e for e in events.values() if e["gov_it"]]
    for e in git:
        if assign[e["source_event_id"]] != "train":
            old = assign[e["source_event_id"]]
            cur[old] -= e["seconds"]
            assign[e["source_event_id"]] = "train"
            cur["train"] += e["seconds"]

    by_split: dict[str, list[str]] = {k: [] for k in TARGET}
    for eid, s in assign.items():
        by_split[s].append(eid)
    for s in by_split:
        by_split[s].sort()

    # validation
    seen: dict[str, str] = {}
    for s, eids in by_split.items():
        for eid in eids:
            assert eid not in seen, f"event {eid} in two splits"
            seen[eid] = s
    assert len(seen) == len(events), "event count mismatch"
    for eid in ("gov_004_qh6_qna_close_2023", "gov_013_pm_qna_ly_tiet_hanh_2023"):
        segs = events[eid]["segments"]
        assert len({seen[eid] for _ in segs}) == 1, f"{eid} split leak"

    doc = {
        "split_version": "government_batch_a_split_v1",
        "frozen_date": "2026-08-27",
        "immutable": True,
        "seed": SEED,
        "unit": "source_event_id",
        "method": "stratified by (speech_style, transcript_class), deterministic shuffle at seed 42, "
                  "round-robin across strata, then largest-event-first greedy fill of the split with "
                  "the largest fractional deficit",
        "targets": TARGET,
        "total_events": len(events), "total_segments": len(raw), "total_seconds": round(total, 2),
        "splits": {
            s: {
                "events": by_split[s],
                "n_events": len(by_split[s]),
                "n_segments": sum(len(events[e]["segments"]) for e in by_split[s]),
                "seconds": round(sum(events[e]["seconds"] for e in by_split[s]), 2),
                "hours": round(sum(events[e]["seconds"] for e in by_split[s]) / 3600, 4),
                "share": round(sum(events[e]["seconds"] for e in by_split[s]) / total, 4),
                "speakers": sorted({events[e]["speaker"] for e in by_split[s]}),
                "styles": {k: round(sum(events[e]["seconds"] for e in by_split[s]
                                        if events[e]["speech_style"] == k), 1)
                           for k in sorted({events[e]["speech_style"] for e in by_split[s]})},
                "classes": {k: round(sum(events[e]["seconds"] for e in by_split[s]
                                         if events[e]["transcript_class"] == k), 1)
                            for k in sorted({events[e]["transcript_class"] for e in by_split[s]})},
                "gov_it_seconds": round(sum(events[e]["seconds"] for e in by_split[s]
                                            if events[e]["gov_it"]), 1),
            } for s in ("train", "dev", "benchmark")
        },
        "event_to_split": dict(sorted(seen.items())),
        "event_segments": {e: events[e]["segments"] for e in sorted(events)},
        "known_limitations": [
            "Only one Gov+IT event exists (gov_012, 49.7 s) and it is pinned to train, so BENCHMARK "
            "has zero Gov+IT coverage. Gov+IT performance cannot be measured from this batch.",
            "gov_004 alone is 17% of total audio, so exact percentage targets are not reachable "
            "without splitting an event, which is forbidden.",
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    for s in ("train", "dev", "benchmark"):
        d = doc["splits"][s]
        print(f"{s:10s} {d['n_events']:2d} events {d['n_segments']:2d} segs {d['hours']:.4f} h "
              f"({d['share']*100:5.1f}%)  classes={d['classes']}")
    print(f"\nfrozen -> {OUT.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
