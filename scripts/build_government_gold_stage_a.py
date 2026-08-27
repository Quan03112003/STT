"""Driver for Government GOLD Stage A. Produces CANDIDATE gold only - never `text_gold`."""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from align_government_gold_stage_a import (  # noqa: E402
    align_event, decide, looks_like_caption, normalize, risk_flags,
)

GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
OUT = GOV / "gold_stage_a"


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    raw = jl(GOV / "phowhisper_raw_v2/raw_segments.jsonl")
    inv = {r["source_id"]: r for r in jl(GOV / "manifests/official_transcript_inventory.jsonl")}
    split = json.loads((GOV / "splits/government_batch_a_split_v1.json").read_text())
    e2s = split["event_to_split"]

    by_ev: dict[str, list[dict]] = collections.defaultdict(list)
    for r in sorted(raw, key=lambda x: (x["source_event_id"], x["selected_audio_start_ms"])):
        by_ev[r["source_event_id"]].append(r)

    cands, review, rejected, needs = [], [], [], []

    for eid, segs in sorted(by_ev.items()):
        meta = inv[eid]
        s0 = segs[0]
        common = {
            "source_event_id": eid,
            "dataset_split": e2s[eid],
            "speech_style": s0["speech_style"],
            "transcript_class": s0["transcript_class"],
            "gov_it_overlap": bool(s0.get("gov_it_overlap")),
            "speaker": s0["speaker"],
            "source_url": meta["source_url"],
            "official_source_url": meta.get("transcript_url"),
            "authority": meta.get("authority"),
            "retrieved_date": meta.get("retrieved_date"),
        }

        # --- no usable official text -> NEEDS_AUDIO_GOLD (never fabricate a target)
        if not meta["usable_for_alignment"]:
            for s in segs:
                needs.append({**common,
                    "sample_id": s["segment_id"],
                    "audio_path": s["audio_path"],
                    "start_ms": s["selected_audio_start_ms"],
                    "end_ms": s["selected_audio_end_ms"],
                    "original_audio_start_ms": s["original_audio_start_ms"],
                    "original_audio_end_ms": s["original_audio_end_ms"],
                    "duration_seconds": s["duration_seconds"],
                    "text_raw": s["text_raw"],
                    "reason": meta["reason"],
                    "gold_strategy_next": ("human_audio_correction"
                                           if str(s["transcript_class"]).startswith("C")
                                           else "audio_model_plus_review"),
                    "review_status": "pending_stage_b",
                })
            continue

        # --- align against the official prepared script
        words, seg_of = [], []
        for s in segs:
            base = s["selected_audio_start_ms"] / 1000.0
            for w in s["words"]:
                words.append({"t": w["t"], "s": w["s"] + base, "e": w["e"] + base, "c": w["c"]})
                seg_of.append(s)
        official = (GOV / meta["official_text_path"]).read_text(encoding="utf-8")

        for a in align_event(words, official):
            off_orig = a["official_text_original"]
            off_n = normalize(off_orig, verbalize_numbers=True)
            raw_n = normalize(a.get("raw_text", ""), verbalize_numbers=False)
            flags = risk_flags(raw_n, off_orig, off_n) if a.get("raw_span") else []
            status, reason = decide(a, flags)
            reject_category = None
            if status == "REJECT_ALIGNMENT":
                if looks_like_caption(off_orig):
                    reject_category = "photo_caption_not_speech"
                    reason = ("Photo caption embedded in the official article page, not delivered "
                              "speech. Correctly unmatched in RAW.")
                elif a.get("raw_span"):
                    reject_category = "content_divergence_suspected_ad_lib"
                else:
                    reject_category = "official_line_not_spoken"
            seg = seg_of[a["raw_span"][0]] if a.get("raw_span") else segs[0]
            sid = f"{eid}::u{a['official_index']:04d}"
            rec = {**common,
                "sample_id": sid,
                "audio_id": seg["audio_id"],
                "audio_path": seg["audio_path"],
                "start_ms": a.get("start_ms"),
                "end_ms": a.get("end_ms"),
                "text_raw": a.get("raw_text", ""),
                "official_text_candidate": off_orig,
                "official_text_normalized_for_alignment": off_n,
                "alignment_score": a.get("similarity"),
                "alignment_coverage": a["coverage"],
                "alignment_length_ratio": a.get("length_ratio"),
                "alignment_status": status,
                "alignment_reason": reason,
                "gold_source_type": "official_prepared_script",
                "gold_source_caveat": ("Official 'Toàn văn' is the PREPARED SCRIPT as published, not "
                                       "verbatim audio truth. Candidate only."),
                "risk_flags": flags,
                "official_index": a["official_index"],
                "review_status": "pending_final_audit",
                "reject_category": reject_category,
            }
            if status == "AUTO_ACCEPT_CANDIDATE":
                cands.append(rec)
            elif status == "REVIEW_REQUIRED":
                review.append(rec)
            else:
                rejected.append(rec)

    for name, rows in (("candidate_pairs.jsonl", cands), ("review_queue.jsonl", review),
                       ("rejected_alignments.jsonl", rejected), ("needs_audio_gold.jsonl", needs)):
        (OUT / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                                encoding="utf-8")

    def dur(rows):
        return sum((r.get("end_ms") or 0) - (r.get("start_ms") or 0) for r in rows) / 3600000

    man = {
        "stage": "government_gold_stage_a",
        "date": "2026-08-27",
        "method": "monotonic token-level Ratcliff-Obershelp alignment (difflib.SequenceMatcher) of "
                  "PhoWhisper RAW against official prepared scripts. Deterministic normalization "
                  "(NFC, casefold, punctuation, whitespace, Vietnamese numeral verbalisation). "
                  "No LLM, no embeddings - semantic similarity is intentionally not used because a "
                  "paraphrased script can be semantically close to speech never uttered.",
        "thresholds": {"auto_accept_similarity": 0.85, "auto_accept_coverage": 0.90,
                       "reject_similarity": 0.55, "length_ratio_band": [0.80, 1.25]},
        "policy": {
            "no_text_gold_created": True,
            "document_code_never_auto_accepted": True,
            "tong_thuat_never_gold": True,
            "official_original_preserved": True,
        },
        "counts": {"candidate_pairs": len(cands), "review_queue": len(review),
                   "rejected": len(rejected), "needs_audio_gold": len(needs)},
        "hours": {"candidate_pairs": round(dur(cands), 4), "review_queue": round(dur(review), 4),
                  "rejected": round(dur(rejected), 4),
                  "needs_audio_gold": round(sum(r["duration_seconds"] for r in needs) / 3600, 4)},
    }
    (OUT / "alignment_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2),
                                                 encoding="utf-8")
    print(json.dumps(man["counts"], indent=2))
    print(json.dumps(man["hours"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
