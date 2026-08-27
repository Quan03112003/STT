#!/usr/bin/env python3
"""Recompute Stage-B DERIVED metadata from already-stored texts. No Gemini call.

Fixes two defects found in the smoke test:
  1. PERSON_NAME_OR_LOCATION fired on 100% of RAW->Gemini comparisons, because RAW is
     lowercase and the detector keyed on capitalisation. Now case-insensitive, and the
     capitalisation-only signal is reported separately as a formatting change.
  2. audio_verdict returned UNCERTAIN when official and RAW BOTH matched Gemini
     perfectly (o == r == 1.0), because neither strict-inequality branch fired.

text_raw, official_text_candidate and gemini_audio_candidate are never modified.
"""
from __future__ import annotations
import json, sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import gov_stage_b_lib as L  # noqa: E402

OUT = L.STAGE_B
FILES = ["audio_gold_candidates.jsonl", "review_resolutions.jsonl", "auto_accept_audit.jsonl"]


def verdict(o: float, r: float, uncertain: bool) -> str:
    if uncertain:
        return "UNCERTAIN"
    if o >= 0.90 and r >= 0.90:
        return "AUDIO_SUPPORTS_OFFICIAL"   # both consistent; official confirmed by audio
    if o >= 0.90:
        return "AUDIO_SUPPORTS_OFFICIAL"
    if r >= 0.90:
        return "AUDIO_SUPPORTS_RAW"
    if max(o, r) < 0.75:
        return "AUDIO_SUPPORTS_NEITHER"
    return "UNCERTAIN"


def main() -> int:
    total = 0
    for fn in FILES:
        p = OUT / fn
        rows = L.jl(p)
        if not rows:
            continue
        for rec in rows:
            raw, gem = rec["text_raw"], rec["gemini_audio_candidate"]
            off = rec.get("official_text_candidate")
            rec["raw_vs_gemini_similarity"] = L.sim(raw, gem)
            rec["gemini_changed_from_raw"] = rec["raw_vs_gemini_similarity"] < 0.995
            rec["gemini_change_risk_flags"] = sorted(set(
                L.change_flags(raw, gem) + L.name_change_flags(raw, gem)))
            rec["formatting_only_casing_restored"] = (
                L.norm(raw) == L.norm(gem) and raw != gem)
            if off:
                o = L.sim(off, gem)
                rec["official_vs_gemini_similarity"] = o
                rec["official_vs_gemini_change_flags"] = sorted(set(
                    L.change_flags(off, gem) + L.name_change_flags(off, gem)))
                rec["audio_verdict"] = verdict(o, rec["raw_vs_gemini_similarity"],
                                               bool(rec.get("uncertain")))
                if rec.get("group") == "C_auto_accept_audit":
                    rec["audit_result"] = ("AUDIT_UNCERTAIN" if rec.get("uncertain") else
                                           "AUDIT_MATCH" if o >= 0.97 else
                                           "AUDIT_MINOR_DIFFERENCE" if o >= 0.88 else
                                           "AUDIT_MAJOR_DIFFERENCE")
            risk = sorted(set(rec["gemini_change_risk_flags"]) |
                          set(rec.get("official_vs_gemini_change_flags") or []))
            rec["high_value_review"] = bool(risk)
            reasons = ([f"changed_field:{f}" for f in risk]
                       + (["gemini_uncertain"] if rec.get("uncertain") else [])
                       + (["boundary_uncertain"] if rec.get("boundary_uncertain") else [])
                       + (["large_raw_edit"] if rec["raw_vs_gemini_similarity"] < 0.70 else [])
                       + ([f"verdict:{rec['audio_verdict']}"]
                          if rec.get("audio_verdict") in ("AUDIO_SUPPORTS_NEITHER", "UNCERTAIN") else [])
                       + ([f"audit:{rec['audit_result']}"]
                          if rec.get("audit_result") == "AUDIT_MAJOR_DIFFERENCE" else []))
            rec["stage_b_review_reasons"] = reasons
            rec["needs_stage_b_review"] = bool(reasons)
            total += 1
        tmp = p.with_suffix(".jsonl.tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        tmp.replace(p)

    # rebuild the review queue from the corrected records
    rq = [r for fn in FILES for r in L.jl(OUT / fn) if r.get("needs_stage_b_review")]
    tmp = (OUT / "stage_b_review_queue.jsonl").with_suffix(".jsonl.tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rq), encoding="utf-8")
    tmp.replace(OUT / "stage_b_review_queue.jsonl")
    print(f"recomputed {total} records; review queue = {len(rq)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
