"""Detect reporter-narration lead-ins in Government Batch A RAW transcripts.

A signal-level audio audit cannot find these: a reporter voiceover is speech, recorded
through the same broadcast chain as the floor audio. The reliable evidence is textual —
narration is THIRD-PERSON REPORTED speech ("Thủ tướng cho biết ...") while the floor audio
is FIRST PERSON ("thưa Quốc hội", "theo tôi", "chúng ta").

Reports only. Cuts nothing. Run after PhoWhisper RAW, before any gold alignment.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
DEFAULT_RAW = GOV / "phowhisper_output/government_raw_v1.jsonl"
DEFAULT_OUT = GOV / "audio_audit_v1/narration_findings.json"

# Third-person reporting frames: a narrator attributing speech to someone else.
NARRATION = [
    "cho biết", "cho rằng", "khẳng định", "nhấn mạnh", "nêu rõ", "chỉ rõ", "lưu ý rằng",
    "chia sẻ", "theo đó", "trả lời chất vấn của đại biểu", "chất vấn của đại biểu",
    "trả lời câu hỏi của đại biểu", "phát biểu tại", "tại phiên", "trong phiên",
    "phát biểu kết luận", "đã có ý kiến", "báo cáo trước quốc hội rằng",
]
# Third-person subject references (a speaker does not normally call themselves this).
THIRD_PERSON = ["thủ tướng", "bộ trưởng", "chủ tịch quốc hội", "phó thủ tướng",
                "tổng bí thư", "phó chủ tịch quốc hội", "đại biểu"]
# First-person / direct-address: unambiguous floor speech.
FIRST_PERSON = ["kính thưa", "thưa quốc hội", "thưa các vị đại biểu", "thưa đồng bào",
                "báo cáo quốc hội", "tôi ", "chúng tôi", "chúng ta", "xin cảm ơn",
                "xin trân trọng", "theo tôi", "tôi nghĩ", "tôi xin"]


def _score(text: str) -> tuple[int, int]:
    t = " " + text.lower() + " "
    n = sum(t.count(k) for k in NARRATION) * 2 + sum(t.count(k) for k in THIRD_PERSON)
    f = sum(t.count(k) for k in FIRST_PERSON) * 2
    return n, f


def analyse(rec: dict[str, Any], head_s: float, win_words: int) -> dict[str, Any]:
    words = rec.get("words") or []
    out: dict[str, Any] = {"id": rec["id"], "duration_s": rec.get("duration_seconds")}
    if not words:
        out["status"] = "no_word_timings"
        return out

    # Score the PREFIX only. A 30 s head window bleeds past the narration boundary into
    # the speaker's own first-person speech and masks the narration entirely.
    prefix = words[:win_words]
    out["prefix_text"] = " ".join(w["t"] for w in prefix)
    n_pre, f_pre = _score(out["prefix_text"])
    out.update(prefix_words=len(prefix), prefix_narration_score=n_pre,
               prefix_first_person_score=f_pre)

    # Last narration marker inside the head region -> lower bound for where narration ends.
    head = [w for w in words if w["s"] <= head_s]
    last_marker_t = None
    joined, offsets = "", []
    for w in head:
        offsets.append((len(joined), w["s"]))
        joined += w["t"] + " "
    low = joined.lower()
    for kw in NARRATION:
        idx = low.rfind(kw)
        if idx >= 0:
            t = next((tm for off, tm in reversed(offsets) if off <= idx), None)
            if t is not None and (last_marker_t is None or t > last_marker_t):
                last_marker_t = t

    suspect = n_pre >= 2 and n_pre > f_pre
    out["narration_suspected"] = bool(suspect)
    out["last_narration_marker_s"] = round(last_marker_t, 2) if last_marker_t is not None else None
    # Lower bound only: the narrator keeps talking for some words after the final marker.
    # A precise cut needs diarization (speaker turn) confirmation - deliberately not guessed here.
    out["narration_cut_lower_bound_s"] = out["last_narration_marker_s"] if suspect else None
    out["cut_confirmed"] = False
    if suspect:
        out["evidence"] = (
            f"prefix ({len(prefix)} words) narration score {n_pre} vs first-person {f_pre}; "
            f"last third-person reporting marker at {out['last_narration_marker_s']}s. "
            f"Cut point NOT final - requires diarization/listening confirmation."
        )
    else:
        out["evidence"] = f"prefix reads as direct speech (narration {n_pre}, first-person {f_pre})"
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw", type=Path, default=DEFAULT_RAW)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--head-seconds", type=float, default=30.0)
    ap.add_argument("--window-words", type=int, default=30)
    a = ap.parse_args()

    recs = [json.loads(l) for l in a.raw.read_text(encoding="utf-8").splitlines() if l.strip()]
    recs = [r for r in recs if r.get("phowhisper_status") == "success"]
    findings = [analyse(r, a.head_seconds, a.window_words) for r in recs]

    sus = [f for f in findings if f.get("narration_suspected")]
    cut = sum(f["narration_cut_lower_bound_s"] for f in sus if f.get("narration_cut_lower_bound_s"))
    summary = {
        "transcripts_analysed": len(findings),
        "narration_suspected": len(sus),
        "suspected_ids": [f["id"] for f in sus],
        "narration_lower_bound_seconds_total": round(cut, 1),
        "narration_lower_bound_hours_total": round(cut / 3600, 4),
        "note": "Report only. No audio was cut. Confirm by listening before removing any span.",
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"summary": summary, "per_file": findings},
                                ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print()
    for f in findings:
        mark = "NARRATION" if f.get("narration_suspected") else "direct   "
        cutv = f.get("narration_cut_lower_bound_s")
        print(f"{mark} {f['id']:40s} cut={str(cutv):>7s}  {f.get('evidence','')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
