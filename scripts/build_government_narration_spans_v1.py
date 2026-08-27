"""Government Batch A: decide KEEP/DROP spans for the narration-affected cluster and cut
audio_selected_v2/.

Evidence per span (all three required, never one alone):
  1. production diarization speaker turn  (sherpa-onnx pyannote-seg-3.0 + eres2net)
  2. PhoWhisper word timestamps
  3. transcript register cues (third-person reporting vs first person)

Boundaries are snapped to nearby silence so no phoneme is clipped, without dragging
seconds of narration in for "context".

Preserves audio_downloaded/ and audio_selected/ unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[1]
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
SRC_DIR = GOV / "audio_selected"
DST_DIR = GOV / "audio_selected_v2"
REVIEW_DIR = GOV / "audio_review_required"

AFFECTED = [
    "gov_012_pm_qna_digital_economy_2023", "gov_013_pm_qna_ly_tiet_hanh_2023",
    "gov_014_pm_qna_duong_khac_mai_2023", "gov_015_pm_qna_cam_thi_man_2023",
    "gov_016_pm_qna_mai_thi_phuong_hoa_2023", "gov_017_pm_qna_pham_thi_hong_yen_2023",
]

# Span decisions. Times are seconds in the audio_selected/ file.
# Derived from diarization turns + word timings + register cues (see reason strings).
SPANS: dict[str, list[dict]] = {
    "gov_012_pm_qna_digital_economy_2023": [
        {"start": 0.00, "end": 5.30, "speaker_label": "SPEAKER_00", "role_class": "unknown",
         "decision": "REVIEW_REQUIRED", "confidence": "low",
         "reason": "Framing text 'kính thưa quốc hội, đại biểu Văn Thị Bạch Tuyết, đại biểu Quốc hội "
                   "TP Hồ Chí Minh, về vấn đề phát triển kinh tế số'. Diarization assigns it to the SAME "
                   "voice as the confirmed narration that immediately follows, and it contains no actual "
                   "question - it names who asked and on what topic. Evidence therefore points to narrator "
                   "framing rather than a delegate question, but this contradicts the stated expectation of "
                   "a delegate question, so it is NOT dropped and NOT frozen into v2. Human adjudication."},
        {"start": 5.30, "end": 19.02, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "Third-person reporting frame begins exactly at 5.30s: 'Thủ tướng Phạm Minh Chính cho "
                   "biết ...'. Same diarization voice as head, distinct from the body speaker."},
        {"start": 20.16, "end": 69.79, "speaker_label": "SPEAKER_01", "role_class": "direct_government_speech",
         "decision": "KEEP", "confidence": "high",
         "reason": "Prime Minister direct speech; first-person plural register ('chúng ta đang tiếp tục hoàn "
                   "thiện thể chế'). Distinct diarization voice sustained for ~50 s."},
        {"start": 69.79, "end": 82.38, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "Narration outro: 'Thủ tướng cho biết thêm thời gian tới sẽ tập trung ...'. Returns to the "
                   "head narrator voice. Trailing 1.1 s fragment sits inside this outro region."},
    ],
    "gov_013_pm_qna_ly_tiet_hanh_2023": [
        {"start": 0.00, "end": 11.86, "speaker_label": "SPEAKER_01", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "'... trả lời chất vấn của đại biểu Lý Thị Hạnh ... Thủ tướng Phạm Minh Chính cho biết'."},
        {"start": 11.86, "end": 47.91, "speaker_label": "SPEAKER_00", "role_class": "direct_government_speech",
         "decision": "KEEP", "confidence": "high",
         "reason": "PM direct speech, first person: 'chúng tôi nhận khuyết điểm ... chúng tôi sẽ lãnh đạo chỉ đạo'."},
        {"start": 47.91, "end": 56.68, "speaker_label": "SPEAKER_01", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "MID-CLIP narration bridge, narrator voice returns: 'Thủ tướng nhận định phải tăng cường "
                   "giám sát kiểm tra đôn đốc'. Third-person attribution."},
        {"start": 56.68, "end": 129.43, "speaker_label": "SPEAKER_00", "role_class": "direct_government_speech",
         "decision": "KEEP", "confidence": "high",
         "reason": "PM direct speech resumes: 'chúng ta đã nói rồi ... chúng ta cần phải'."},
    ],
    "gov_014_pm_qna_duong_khac_mai_2023": [
        {"start": 0.00, "end": 18.66, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "'Trả lời câu hỏi của đại biểu Dương Khắc Mai ...' - narrator framing."},
        {"start": 18.66, "end": 93.55, "speaker_label": "SPEAKER_01", "role_class": "direct_government_speech",
         "decision": "KEEP", "confidence": "high",
         "reason": "PM direct speech: 'chúng ta đang thực hiện một cái đường lối đối ngoại độc lập tự chủ'."},
        {"start": 93.55, "end": 108.07, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "Narration outro: 'Thủ tướng cho biết việc này là việc cụ thể và đề nghị Bộ trưởng ...'."},
    ],
    "gov_015_pm_qna_cam_thi_man_2023": [
        {"start": 0.00, "end": 17.16, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "'... đại biểu Cầm Thị Mẫn ... Thủ tướng Phạm Minh Chính cho biết ...'."},
        {"start": 17.16, "end": 86.47, "speaker_label": "SPEAKER_01", "role_class": "direct_government_speech",
         "decision": "KEEP", "confidence": "high",
         "reason": "PM direct speech: 'tôi nghĩ là có mấy cái việc chúng ta cần phải làm'."},
        {"start": 86.47, "end": 97.56, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "Narration outro plus ETV sign-off: 'Thủ tướng đề nghị ... cảm ơn và hẹn gặp lại'."},
    ],
    "gov_016_pm_qna_mai_thi_phuong_hoa_2023": [
        {"start": 0.00, "end": 12.21, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "'Tại phiên thảo luận sáng mùng 8 tháng 11 ... Thủ tướng cho biết ...'."},
        {"start": 12.21, "end": 67.51, "speaker_label": "SPEAKER_01", "role_class": "direct_government_speech",
         "decision": "KEEP", "confidence": "high",
         "reason": "PM direct speech: 'theo tôi là nó cũng phải hài hoà hợp lý'."},
        {"start": 67.51, "end": 81.14, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "Narration outro: 'Thủ tướng cho biết thời gian tới sẽ đề nghị các Bộ trưởng ...'."},
    ],
    "gov_017_pm_qna_pham_thi_hong_yen_2023": [
        {"start": 0.00, "end": 23.86, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "'... trả lời chất vấn của đại biểu Phạm Thị Hồng Yến ... Thủ tướng Phạm Minh Chính cho biết ...'."},
        {"start": 23.86, "end": 87.58, "speaker_label": "SPEAKER_01", "role_class": "direct_government_speech",
         "decision": "KEEP", "confidence": "high",
         "reason": "PM direct speech: 'chúng ta phải có công ăn việc làm tạo sinh kế cho người dân'."},
        {"start": 87.58, "end": 96.50, "speaker_label": "SPEAKER_00", "role_class": "reporter_narration",
         "decision": "DROP", "confidence": "high",
         "reason": "Narration outro: 'Thủ tướng cho biết lao động ở khu vực phi chính thức còn cao ...'."},
    ],
}

PAD_S = 0.12          # small margin so no phoneme is clipped
SNAP_WINDOW_S = 0.50  # search radius for a nearby pause


def _pauses(x: np.ndarray, sr: int) -> np.ndarray:
    """Boolean per-10 ms-frame: True where the frame is below the speech threshold."""
    W, H = int(0.025 * sr), int(0.010 * sr)
    n = 1 + (len(x) - W) // H
    idx = np.arange(W)[None, :] + H * np.arange(n)[:, None]
    e = 20 * np.log10(np.sqrt(((x[idx] * np.hanning(W)) ** 2).mean(1)) + 1e-12)
    thr = max(np.percentile(e, 10) + 12, np.percentile(e, 95) - 30)
    return e <= thr


def _snap(t: float, quiet: np.ndarray, sr: int, dur: float, prefer_later: bool) -> float:
    """Move t to the nearest quiet frame within SNAP_WINDOW_S, if one exists."""
    H = 0.010
    lo, hi = max(0.0, t - SNAP_WINDOW_S), min(dur, t + SNAP_WINDOW_S)
    i0, i1 = int(lo / H), min(int(hi / H), len(quiet) - 1)
    if i1 <= i0:
        return t
    cand = [i for i in range(i0, i1 + 1) if quiet[i]]
    if not cand:
        return t
    best = min(cand, key=lambda i: (abs(i * H - t), -i if prefer_later else i))
    return round(best * H, 3)


def sha16(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:16]


def run(args: argparse.Namespace) -> int:
    DST_DIR.mkdir(parents=True, exist_ok=True)
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    manifest = [json.loads(l) for l in (GOV / "audio_selected_manifest.jsonl").read_text(
        encoding="utf-8").splitlines() if l.strip()]
    by_id = {r["id"]: r for r in manifest}

    audit_rows, v2_rows = [], []

    # 1. unaffected sources: copy through unchanged
    for r in manifest:
        if r["id"] in AFFECTED:
            continue
        src = GOV / r["selected_file"]
        dst = DST_DIR / src.name
        if not dst.exists() or sha16(dst) != r["sha256_16"]:
            shutil.copy2(src, dst)
        v2 = dict(r)
        v2.update(v2_action="copied_unchanged", v2_file=f"audio_selected_v2/{src.name}",
                  narration_reviewed=False)
        v2_rows.append(v2)

    # 2. affected sources: cut KEEP spans
    for rid in AFFECTED:
        base = by_id[rid]
        src = GOV / base["selected_file"]
        x, sr = sf.read(str(src), dtype="int32")
        if x.ndim > 1:
            x = x[:, 0]
        xf = x.astype(np.float64) / 2 ** 31
        dur = len(x) / sr
        quiet = _pauses(xf, sr)

        spans = SPANS[rid]
        kept, dropped, review = [], [], []
        part_n = 0
        for sp in spans:
            s, e = sp["start"], sp["end"]
            if sp["decision"] == "KEEP":
                s2 = _snap(max(0.0, s - PAD_S), quiet, sr, dur, prefer_later=False)
                e2 = _snap(min(dur, e + PAD_S), quiet, sr, dur, prefer_later=True)
                part_n += 1
                name = f"{rid}_P{part_n:02d}.flac"
                out = DST_DIR / name
                sf.write(str(out), x[int(s2 * sr):int(e2 * sr)], sr, subtype="PCM_24")
                rec = dict(sp)
                rec.update(start_ms=int(round(s2 * 1000)), end_ms=int(round(e2 * 1000)),
                           snapped_from=[s, e], duration_s=round(e2 - s2, 3),
                           part_id=f"P{part_n:02d}", file=f"audio_selected_v2/{name}",
                           sha256_16=sha16(out))
                kept.append(rec)
                v2 = dict(base)
                v2.update(id=f"{rid}_P{part_n:02d}", v2_action="narration_cleaned_span",
                          v2_file=f"audio_selected_v2/{name}",
                          selected_file=f"audio_selected_v2/{name}",
                          selected_duration_s=round(e2 - s2, 3),
                          source_event_id=rid, audio_part_id=f"P{part_n:02d}",
                          span_start_in_selected_ms=int(round(s2 * 1000)),
                          span_end_in_selected_ms=int(round(e2 * 1000)),
                          speaker_label=sp["speaker_label"], role_class=sp["role_class"],
                          sha256_16=sha16(out), narration_reviewed=True)
                v2_rows.append(v2)
            elif sp["decision"] == "REVIEW_REQUIRED":
                name = f"{rid}_REVIEW_{int(s*1000):06d}_{int(e*1000):06d}.flac"
                out = REVIEW_DIR / name
                sf.write(str(out), x[int(s * sr):int(e * sr)], sr, subtype="PCM_24")
                rec = dict(sp)
                rec.update(start_ms=int(round(s * 1000)), end_ms=int(round(e * 1000)),
                           duration_s=round(e - s, 3), file=f"audio_review_required/{name}")
                review.append(rec)
            else:
                rec = dict(sp)
                rec.update(start_ms=int(round(s * 1000)), end_ms=int(round(e * 1000)),
                           duration_s=round(e - s, 3))
                dropped.append(rec)

        audit_rows.append({
            "source_id": rid, "source_event_id": rid,
            "original_selected_duration_s": round(dur, 3),
            "kept_duration_s": round(sum(k["duration_s"] for k in kept), 3),
            "dropped_narration_duration_s": round(sum(d["duration_s"] for d in dropped), 3),
            "review_required_duration_s": round(sum(r["duration_s"] for r in review), 3),
            "speaker_labels": sorted({sp["speaker_label"] for sp in spans}),
            "n_keep_spans": len(kept), "n_drop_spans": len(dropped),
            "diarization": {
                "engine": "sherpa-onnx OfflineSpeakerDiarization",
                "segmentation_model": "sherpa-onnx-pyannote-segmentation-3-0",
                "embedding_model": "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k",
                "pass": "production default (num_speakers=-1, cluster_threshold=0.80)",
            },
            "spans": kept + dropped + review,
        })
        print(f"{rid:40s} {dur:7.2f}s -> keep {sum(k['duration_s'] for k in kept):7.2f}s "
              f"({len(kept)} part(s))  drop {sum(d['duration_s'] for d in dropped):6.2f}s  "
              f"review {sum(r['duration_s'] for r in review):5.2f}s")

    (GOV / "manifests").mkdir(exist_ok=True)
    (GOV / "manifests/narration_audit.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in audit_rows), encoding="utf-8")
    v2_rows.sort(key=lambda r: r["id"])
    (GOV / "audio_selected_v2_manifest.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in v2_rows), encoding="utf-8")

    tot_drop = sum(r["dropped_narration_duration_s"] for r in audit_rows)
    tot_keep = sum(r["kept_duration_s"] for r in audit_rows)
    tot_rev = sum(r["review_required_duration_s"] for r in audit_rows)
    print(f"\nnarration removed  : {tot_drop:.2f} s")
    print(f"direct speech kept : {tot_keep:.2f} s")
    print(f"review required    : {tot_rev:.2f} s")
    print(f"v2 manifest entries: {len(v2_rows)}")
    print(f"v2 total hours     : {sum(r['selected_duration_s'] for r in v2_rows)/3600:.4f}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    raise SystemExit(run(ap.parse_args()))
