#!/usr/bin/env python3
"""Merge the human-confirmed benchmark review into a frozen Government Benchmark V1.

The reviewer listened to all 21 clips and accepted the Gemini audio candidate for every
one. This script records those decisions verbatim, merges them with the 56 benchmark pairs
Stage C had already accepted, and freezes the result as a versioned artifact.

Guarantees:
  * the Gemini candidate is copied BYTE-FOR-BYTE into text_gold - never normalised;
  * text_raw is never touched;
  * gold_stage_c/ is read-only here, so the existing final GOLD (train/dev included) and
    the remaining train/dev manual queue are left exactly as they were;
  * the frozen source_event_id -> split map is the only authority on membership.

No model call is made.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import gov_stage_b_lib as L                      # noqa: E402
from gov_vi_numerals import toks                 # noqa: E402
import difflib                                   # noqa: E402

GOV = L.GOV
STAGE_C = GOV / "gold_stage_c"
PACK = GOV / "benchmark_review_v1"
OUT = GOV / "benchmark_v1"
VERSION = "government_benchmark_v1"
RUNNER = "freeze_government_benchmark_v1"

DECISION = "ACCEPT_GEMINI"
NOTE = "Human listened to audio and confirmed Gemini transcript."
MAX_CONTIGUOUS_INSERT = 8


def coverage(raw: str, gold: str) -> tuple[int, int]:
    a, b = toks(raw), toks(gold)
    total = longest = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            d = (j2 - j1) - (i2 - i1)
            if d > 0:
                total += d
                longest = max(longest, d)
    return total, longest


def _lev(a: list, b: list) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def main() -> int:
    now = datetime.now(timezone.utc).isoformat()
    OUT.mkdir(parents=True, exist_ok=True)

    split_doc = json.loads((GOV / "splits/government_batch_a_split_v1.json").read_text("utf-8"))
    event_to_split = {e: s for s, d in split_doc["splits"].items() for e in d["events"]}

    pack = [json.loads(l) for l in (PACK / "benchmark_review.jsonl")
            .read_text(encoding="utf-8").splitlines() if l.strip()]
    existing = [json.loads(l) for l in (STAGE_C / "final_benchmark.jsonl")
                .read_text(encoding="utf-8").splitlines() if l.strip()]

    # ------------------------------------------------------- 1. record the decisions
    for r in pack:
        r["HUMAN_DECISION"] = DECISION
        r["HUMAN_GOLD"] = r["gemini_candidate"]      # byte-for-byte, no normalisation
        r["REVIEW_NOTE"] = NOTE
        r["human_reviewed_at"] = now
        r["current_status"] = "HUMAN_CONFIRMED"

    (PACK / "benchmark_review.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in pack), encoding="utf-8")

    csv_path = PACK / "benchmark_review.csv"
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
    by_id = {r["sample_id"]: r for r in pack}
    for row in rows:
        src = by_id[row["sample_id"]]
        row["HUMAN_DECISION"] = DECISION
        row["HUMAN_GOLD"] = src["gemini_candidate"]
        row["REVIEW_NOTE"] = NOTE
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(rows)

    (OUT / "human_review_decisions.jsonl").write_text(
        "".join(json.dumps({
            "sample_id": r["sample_id"], "source_event_id": r["source_event_id"],
            "review_order": r["review_order"], "priority_reason": r["priority_reason"],
            "review_clip_path": r["review_clip_path"],
            "clip_duration_ms": r["clip_duration_ms"],
            "remaining_risk_flags": r["remaining_risk_flags"],
            "suggested_review_question": r["suggested_review_question"],
            "HUMAN_DECISION": DECISION, "HUMAN_GOLD": r["gemini_candidate"],
            "REVIEW_NOTE": NOTE, "human_reviewed_at": now,
            "review_pack": "government_benchmark_review_v1",
        }, ensure_ascii=False) + "\n" for r in pack), encoding="utf-8")

    # ------------------------------------------------------- 2. build the new pairs
    new_pairs = []
    for r in pack:
        ev = r["source_event_id"]
        raw, gold = r["text_raw"], r["HUMAN_GOLD"]
        cov_total, cov_max = coverage(raw, gold)
        ratio = len(gold.split()) / max(1, len(raw.split()))
        new_pairs.append({
            "sample_id": r["sample_id"],
            "source_id": ev,
            "source_event_id": ev,
            "dataset_split": event_to_split[ev],
            "audio_path": r["audio_path"],
            "start_ms": r["segment_start_ms"],
            "end_ms": r["segment_end_ms"],
            "source_start_ms": r["start_ms"],
            "source_end_ms": r["end_ms"],
            "window_of": None if "::w" not in r["sample_id"] else ev,
            "window_index": None,
            "text_raw": raw,
            "text_gold": gold,
            "gold_source": "human_audio_verified",
            "gold_provenance": {
                "official_source_url": r["official_source_url"],
                "source_url": r["source_url"],
                "gemini_model": None,
                "prompt_version": None,
                "label_source": "human_audio_review",
                "human_decision": DECISION,
                "human_review_note": NOTE,
                "human_reviewed_at": now,
                "review_pack": "government_benchmark_review_v1",
                "review_clip_path": r["review_clip_path"],
                "review_clip_padding_ms": {"before": r["pad_before_ms"],
                                           "after": r["pad_after_ms"]},
                "candidate_confirmed": "gemini_audio_candidate",
                "stage_b_review_reasons": r["risk_flags"],
                "stage_c_resolved_flags": r["resolved_by_stage_c"],
                "stage_c_unresolved_flags": r["remaining_risk_flags"],
                "benchmark_version": VERSION,
                "frozen_at": now,
            },
            "stage_a_status": "NEEDS_AUDIO_GOLD_OR_REVIEW",
            "stage_b_status": "pending_stage_c_adjudication",
            "stage_c_adjudication_rule": ["human_audio_confirmed_v1"],
            "risk_flags_original": r["risk_flags"],
            "speech_style": None,
            "transcript_class": None,
            "speaker": r["speaker"],
            "gov_it_overlap": None,
            "raw_word_count": len(raw.split()),
            "gold_word_count": len(gold.split()),
            "gold_raw_length_ratio": round(ratio, 4),
            "gold_insert_excess_tokens": cov_total,
            "gold_max_contiguous_insert": cov_max,
            "coverage_flag": ("RAW_COVERAGE_INSERTION"
                              if cov_max >= MAX_CONTIGUOUS_INSERT else None),
            "final_review_status": "accepted_human_audio_v1",
        })

    # style/class/gov_it are event-level facts; recover them from the Stage-C pairs
    ev_meta: dict[str, dict] = {}
    for g in [json.loads(l) for l in (STAGE_C / "final_gold_pairs.jsonl")
              .read_text(encoding="utf-8").splitlines() if l.strip()]:
        ev_meta.setdefault(g["source_event_id"], g)
    for p in new_pairs:
        m = ev_meta.get(p["source_event_id"])
        if m:
            p["speech_style"] = m["speech_style"]
            p["transcript_class"] = m["transcript_class"]
            p["gov_it_overlap"] = m["gov_it_overlap"]
    # gov_013 has no Stage-C pair at all - take its facts from the Stage-B record instead
    sb = {}
    for fn in ("audio_gold_candidates.jsonl", "review_resolutions.jsonl"):
        for l in (GOV / "gold_stage_b" / fn).read_text(encoding="utf-8").splitlines():
            if l.strip():
                x = json.loads(l)
                sb[x["sample_id"]] = x
    for p in new_pairs:
        if p["speech_style"] is None and p["sample_id"] in sb:
            x = sb[p["sample_id"]]
            p["speech_style"] = x.get("speech_style")
            p["transcript_class"] = x.get("transcript_class")
            p["gov_it_overlap"] = x.get("gov_it_overlap")
        if p["sample_id"] in sb:
            p["gold_provenance"]["gemini_model"] = sb[p["sample_id"]].get("gemini_model")
            p["gold_provenance"]["prompt_version"] = sb[p["sample_id"]].get("prompt_version")

    bench = sorted(existing + new_pairs, key=lambda g: (g["source_event_id"], g["start_ms"]))

    # ------------------------------------------------------- 3. validation
    for g in bench:
        g.setdefault("coverage_flag", None)
    wrong_split = [g["sample_id"] for g in bench
                   if event_to_split.get(g["source_event_id"]) != "benchmark"]
    ev_split: dict[str, set] = {}
    for g in bench:
        ev_split.setdefault(g["source_event_id"], set()).add(g["dataset_split"])
    leakage = {k: sorted(v) for k, v in ev_split.items() if len(v) > 1}
    train_dev_ids = set()
    for fn in ("final_train.jsonl", "final_dev.jsonl"):
        for l in (STAGE_C / fn).read_text(encoding="utf-8").splitlines():
            if l.strip():
                train_dev_ids.add(json.loads(l)["sample_id"])
    cross = sorted({g["sample_id"] for g in bench} & train_dev_ids)
    ids = Counter(g["sample_id"] for g in bench)
    dupes = {k: v for k, v in ids.items() if v > 1}
    missing_prov = [g["sample_id"] for g in bench
                    if not g.get("gold_source") or not g.get("gold_provenance")
                    or not g.get("stage_c_adjudication_rule")]
    unresolved = [g["sample_id"] for g in bench
                  if g["final_review_status"] not in
                  ("accepted_stage_c", "accepted_human_audio_v1")]
    empty = [g["sample_id"] for g in bench
             if not g["text_raw"].strip() or not g["text_gold"].strip()]
    mutated = [r["sample_id"] for r in pack if r["HUMAN_GOLD"] != r["gemini_candidate"]]
    # every human pair's GOLD must still be byte-identical to what Stage B stored
    against_stage_b = [p["sample_id"] for p in new_pairs
                       if p["sample_id"] in sb
                       and p["text_gold"] != sb[p["sample_id"]]["gemini_audio_candidate"]]
    raw_mutated = [p["sample_id"] for p in new_pairs
                   if p["sample_id"] in sb and p["text_raw"] != sb[p["sample_id"]]["text_raw"]]
    # overlapping audio spans inside one file would double-count benchmark audio
    spans: dict[str, list] = {}
    for g in bench:
        spans.setdefault(g["audio_path"], []).append((g["start_ms"], g["end_ms"], g["sample_id"]))
    overlaps = []
    for k, v in spans.items():
        v.sort()
        for i in range(1, len(v)):
            if v[i][0] < v[i - 1][1]:
                overlaps.append((v[i - 1][2], v[i][2]))

    gates = {
        "source_event_leakage": len(leakage),
        "non_benchmark_events_present": len(wrong_split),
        "sample_in_train_or_dev": len(cross),
        "duplicate_sample_ids": len(dupes),
        "unresolved_benchmark_items": len(unresolved),
        "missing_provenance": len(missing_prov),
        "empty_text_pairs": len(empty),
        "human_gold_normalised": len(mutated),
        "human_gold_differs_from_stage_b": len(against_stage_b),
        "raw_mutated": len(raw_mutated),
        "overlapping_audio_spans": len(overlaps),
    }
    frozen = all(v == 0 for v in gates.values())

    # ------------------------------------------------------- 4. metrics
    wer_n = wer_d = cer_n = cer_d = 0
    ratios, ident = [], 0
    corr: Counter[str] = Counter()
    for g in bench:
        a, b = L.norm(g["text_raw"]).split(), L.norm(g["text_gold"]).split()
        wer_n += _lev(a, b); wer_d += len(a)
        ca, cb = L.norm(g["text_raw"]), L.norm(g["text_gold"])
        cer_n += _lev(list(ca), list(cb)); cer_d += len(ca)
        ratios.append(g["gold_raw_length_ratio"])
        ident += (a == b)
        for f in set(L.change_flags(g["text_raw"], g["text_gold"])
                     + L.name_change_flags(g["text_raw"], g["text_gold"])):
            corr[f] += 1
    ratios.sort()
    seconds = sum(g["end_ms"] - g["start_ms"] for g in bench) / 1000.0
    ev_stats = {}
    for g in bench:
        d = ev_stats.setdefault(g["source_event_id"], {"pairs": 0, "seconds": 0.0,
                                                       "speakers": set(), "styles": set()})
        d["pairs"] += 1
        d["seconds"] += (g["end_ms"] - g["start_ms"]) / 1000
        d["speakers"].add(g["speaker"])
        d["styles"].add(g["speech_style"])
    ev_stats = {k: {"pairs": v["pairs"], "hours": round(v["seconds"] / 3600, 4),
                    "speakers": sorted(v["speakers"]), "styles": sorted(v["styles"])}
                for k, v in sorted(ev_stats.items())}

    out_file = OUT / f"{VERSION}.jsonl"
    out_file.write_text("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in bench),
                        encoding="utf-8")

    manifest = {
        "benchmark_version": VERSION,
        "runner_version": RUNNER,
        "frozen_at": now,
        "immutable": True,
        "llm_calls_made": 0,
        "split_version": split_doc["split_version"],
        "composition": {
            "from_stage_c_deterministic": len(existing),
            "from_human_audio_review": len(new_pairs),
            "total_pairs": len(bench),
        },
        "totals": {
            "pairs": len(bench),
            "hours": round(seconds / 3600, 4),
            "events": len(ev_stats),
            "speakers": sorted({g["speaker"] for g in bench}),
            "raw_words": sum(g["raw_word_count"] for g in bench),
            "gold_words": sum(g["gold_word_count"] for g in bench),
        },
        "by_event": ev_stats,
        "by_gold_source": dict(Counter(g["gold_source"] for g in bench).most_common()),
        "by_speech_style": dict(Counter(g["speech_style"] for g in bench).most_common()),
        "by_transcript_class": dict(Counter(g["transcript_class"] for g in bench).most_common()),
        "by_speaker_pairs": dict(Counter(g["speaker"] for g in bench).most_common()),
        "gov_013_restored": {
            "present": any(g["source_event_id"] == "gov_013_pm_qna_ly_tiet_hanh_2023"
                           for g in bench),
            "pairs": sum(1 for g in bench
                         if g["source_event_id"] == "gov_013_pm_qna_ly_tiet_hanh_2023"),
        },
        "quality": {
            "raw_to_gold_wer": round(wer_n / max(1, wer_d), 4),
            "raw_to_gold_cer": round(cer_n / max(1, cer_d), 4),
            "identity_rate": round(ident / len(bench), 4),
            "gold_raw_ratio_p50": ratios[len(ratios) // 2],
            "gold_raw_ratio_p95": ratios[int(0.95 * (len(ratios) - 1))],
            "gold_raw_ratio_max": ratios[-1],
            "correction_counts": dict(corr.most_common()),
            "coverage_flagged_pairs": [g["sample_id"] for g in bench if g["coverage_flag"]],
        },
        "human_review": {
            "items_reviewed": len(pack),
            "audio_minutes_reviewed": round(
                sum(r["clip_duration_ms"] for r in pack) / 60000, 2),
            "decisions": dict(Counter(r["HUMAN_DECISION"] for r in pack)),
            "accept_rate": round(sum(1 for r in pack if r["HUMAN_DECISION"] == DECISION)
                                 / len(pack), 4),
            "note": NOTE,
        },
        "validation": {**gates, "detail": {
            "leakage": leakage, "duplicates": dupes, "cross_split": cross,
            "unresolved": unresolved, "missing_provenance": missing_prov,
            "overlapping_audio_spans": overlaps}},
        "unchanged_by_this_step": [
            "gold_stage_c/final_gold_pairs.jsonl", "gold_stage_c/final_train.jsonl",
            "gold_stage_c/final_dev.jsonl", "gold_stage_c/final_benchmark.jsonl",
            "gold_stage_c/manual_review_remaining.jsonl", "audio_selected_v2/",
        ],
        "outputs": {
            f"{VERSION}.jsonl": len(bench),
            "human_review_decisions.jsonl": len(pack),
        },
        "GOVERNMENT_BENCHMARK_V1_FROZEN": frozen,
    }

    sums = []
    for p in sorted(OUT.glob("*.jsonl")):
        sums.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}")
    (OUT / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    manifest["sha256"] = {s.split("  ")[1]: s.split("  ")[0] for s in sums}

    L.write_json_atomic(OUT / f"{VERSION}_manifest.json", manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if frozen else 1


if __name__ == "__main__":
    raise SystemExit(main())
