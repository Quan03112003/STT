"""Build the canonical Government Batch A RAW v2.

Combines:
  - existing valid RAW for unaffected audio (government_raw_v1.jsonl)
  - new RAW for the narration-cleaned gov_012-gov_017 spans
  - gov_004's four inference parts, all sharing source_event_id = gov_004...

Old artifacts are preserved untouched for audit provenance. No cleanup is applied to
text_raw; word timestamps and confidences are carried through verbatim.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
AUDIT = REPO_ROOT / "Finetune/curator_finetune/data/government_audio_source_pack_v1/government_source_audit_v1"

AFFECTED = {"gov_012_pm_qna_digital_economy_2023", "gov_013_pm_qna_ly_tiet_hanh_2023",
            "gov_014_pm_qna_duong_khac_mai_2023", "gov_015_pm_qna_cam_thi_man_2023",
            "gov_016_pm_qna_mai_thi_phuong_hoa_2023", "gov_017_pm_qna_pham_thi_hong_yen_2023"}


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    v1 = {r["id"]: r for r in jl(GOV / "phowhisper_output/government_raw_v1.jsonl")}
    new = {r["id"]: r for r in jl(GOV / "phowhisper_raw_v2/_new_spans_raw.jsonl")}
    sel = {r["id"]: r for r in jl(GOV / "audio_selected_manifest.jsonl")}
    v2m = {r["id"]: r for r in jl(GOV / "audio_selected_v2_manifest.jsonl")}
    src = {r["id"]: r for r in jl(AUDIT / "selected_sources.jsonl")}
    narr = {r["source_id"]: r for r in jl(GOV / "manifests/narration_audit.jsonl")}

    def event_of(rid: str) -> str:
        for ev in src:
            if rid == ev or rid.startswith(ev + "_"):
                return ev
        return rid

    out: list[dict] = []
    for rid, rec in list(v1.items()) + list(new.items()):
        if rec["phowhisper_status"] != "success":
            continue
        # skip the pre-cleanup RAW of affected sources - superseded by the span records
        if rid in AFFECTED:
            continue
        ev = event_of(rid)
        s = src.get(ev, {})
        selrow = sel.get(rid, {})
        v2row = v2m.get(rid, {})

        # offset chain: downloaded -> selected -> selected_v2
        trim_start_ms = int(round(float(sel.get(ev, {}).get("trim_start_s", 0.0)) * 1000))
        if rid in new:                                    # narration-cleaned span
            sel_start = int(v2row.get("span_start_in_selected_ms", 0))
            sel_end = int(v2row.get("span_end_in_selected_ms", 0))
            part_id = v2row.get("audio_part_id")
            spk = v2row.get("speaker_label")
            role = v2row.get("role_class")
        elif selrow.get("action") == "segmented":         # gov_004 part
            sel_start = int(round(float(selrow["segment_start_s"]) * 1000))
            sel_end = int(round(float(selrow["segment_end_s"]) * 1000))
            part_id = rid.split("_")[-1] if rid.endswith(tuple(f"part{i}" for i in range(1, 9))) else None
            spk = role = None
        else:                                             # whole selected file
            sel_start = 0
            sel_end = int(round(float(rec["duration_seconds"]) * 1000))
            part_id = spk = role = None

        style = s.get("speech_style")
        out.append({
            "segment_id": rid,
            "source_id": ev,
            "source_event_id": ev,
            "audio_id": rid,
            "audio_part_id": part_id,
            "audio_path": rec["audio_path"],
            "duration_seconds": rec["duration_seconds"],
            "original_audio_start_ms": trim_start_ms + sel_start,
            "original_audio_end_ms": trim_start_ms + sel_end,
            "selected_audio_start_ms": sel_start,
            "selected_audio_end_ms": sel_end,
            "speaker_diarization_label": spk,
            "role_class": role or ("direct_government_speech" if style else None),
            "narration_cleaned": rid in new,
            "text_raw": rec["text_raw"],
            "words": rec["words"],
            "raw_char_count": rec["raw_char_count"],
            "raw_word_count": rec["raw_word_count"],
            "mean_word_confidence": rec["mean_word_confidence"],
            "low_conf_word_fraction": rec["low_conf_word_fraction"],
            "confidence_caveat": "PhoWhisper confidence is diagnostic metadata only. It is NOT a GOLD "
                                 "acceptance score and MUST NOT be used to filter training candidates. "
                                 "High-confidence output still contains technical-term, organisation, "
                                 "number and proper-name errors (observed: 'chi phí lô rích tích' for "
                                 "'chi phí logistics').",
            "speech_style": style,
            "domain_tags": s.get("domain_tags_verified") or s.get("domain_tags"),
            "transcript_class": s.get("transcript_class_verified"),
            "gold_strategy": s.get("gold_strategy"),
            "gov_it_overlap": s.get("gov_it_overlap"),
            "speaker": s.get("speaker"),
            "date": s.get("date"),
            "title": s.get("title"),
            "phowhisper_model": rec["phowhisper_model"],
            "phowhisper_config": rec["phowhisper_config"],
            "sha256_16": v2row.get("sha256_16") or selrow.get("sha256_16"),
        })

    out.sort(key=lambda r: r["segment_id"])
    ids = [r["segment_id"] for r in out]
    assert len(ids) == len(set(ids)), "duplicate segment_id"

    dst = GOV / "phowhisper_raw_v2/raw_segments.jsonl"
    dst.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8")

    hrs = sum(r["duration_seconds"] for r in out) / 3600
    events = {r["source_event_id"] for r in out}
    print(f"segments        : {len(out)} (unique ids: {len(set(ids))})")
    print(f"source events   : {len(events)}")
    print(f"audio hours     : {hrs:.4f}")
    print(f"words           : {sum(r['raw_word_count'] for r in out)}")
    print(f"narration-cleaned: {sum(1 for r in out if r['narration_cleaned'])}")
    print(f"gov_004 parts   : {sum(1 for r in out if r['source_event_id'].startswith('gov_004'))} "
          f"(shared event id: {sorted({r['source_event_id'] for r in out if r['segment_id'].startswith('gov_004')})})")
    print(f"output          : {dst.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
