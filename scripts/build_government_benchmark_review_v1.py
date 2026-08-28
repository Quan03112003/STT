#!/usr/bin/env python3
"""Government Benchmark V1 - high-priority HUMAN review pack.

Takes ONLY the unresolved benchmark items out of Stage C and turns them into something a
person can actually sit down and work through: the two candidate texts side by side, the
open question, and a short audio clip cut to the segment so nobody has to scrub a 15
minute recording looking for a timestamp.

This script decides NOTHING. It calls no model, fills no answer, and copies RAW / Gemini /
official text verbatim. HUMAN_DECISION, HUMAN_GOLD and REVIEW_NOTE are left empty on
purpose - the reviewer has to listen.

Frozen inputs are opened read-only: audio_selected_v2/ and gold_stage_c/ are never written.
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
STAGE_C = GOV / "gold_stage_c"
OUT = GOV / "benchmark_review_v1"
CLIPS = OUT / "audio_clips"
RUNNER = "government_benchmark_review_v1"

PAD_MS = 2000
SPLIT = "benchmark"

# Spec S5 review order: the flags whose mistakes are most expensive to leave in a
# benchmark come first.
QUESTIONS = {
    "changed_field:DOCUMENT_CODE":
        "Nghe lại: số hiệu văn bản có được đọc ĐẦY ĐỦ không, hay người nói chỉ đọc dạng rút gọn?",
    "changed_field:PERSON_NAME_OR_LOCATION":
        "Nghe lại: tên người / địa danh được đọc chính xác là gì? So RAW với GEMINI.",
    "changed_field:NUMBER":
        "Nghe lại: các con số được đọc là bao nhiêu? Chú ý mươi/mười, tư/bốn, lăm/năm.",
    "changed_field:DATE":
        "Nghe lại: ngày/tháng/năm có được đọc đầy đủ như GEMINI ghi không?",
    "changed_field:ORGANIZATION":
        "Nghe lại: tên cơ quan/tổ chức mà GEMINI thêm hoặc bỏ có thực sự được đọc không?",
    "boundary_uncertain":
        "Nghe lại: từ ở ranh giới đoạn thuộc về đoạn này hay đoạn kế bên?",
}

PRIORITY = [
    ("changed_field:DOCUMENT_CODE", "DOCUMENT_CODE"),
    ("changed_field:PERSON_NAME_OR_LOCATION", "PERSON_NAME"),
    ("changed_field:NUMBER", "NUMBER"),
    ("changed_field:DATE", "DATE"),
    ("changed_field:ORGANIZATION", "ORGANIZATION"),
    ("boundary_uncertain", "BOUNDARY"),
]


def rank(flags: list[str]) -> tuple[int, str]:
    for i, (flag, label) in enumerate(PRIORITY):
        if flag in flags:
            return i, label
    return len(PRIORITY), "OTHER"


def write_guide(m: dict, records: list[dict]) -> None:
    def rows(d: dict) -> str:
        return "\n".join(f"| `{k}` | {v} |" for k, v in d.items()) or "| — | — |"

    listing = "\n".join(
        f"| {r['review_order']} | `{r['priority_reason']}` | `{r['sample_id']}` | "
        f"{r['clip_duration_ms'] / 1000:.1f}s | {', '.join(f.replace('changed_field:', '') for f in r['remaining_risk_flags'])} |"
        for r in records)

    md = f"""# Government Benchmark V1 — hướng dẫn duyệt thủ công

**Tạo:** {m["built_at"]} · **Số mục:** {m["items"]} · **Tổng audio phải nghe: {m["audio_review_minutes"]} phút**

> Gói này **không chứa câu trả lời nào**. Không có mô hình nào được gọi khi tạo nó
> (`llm_calls_made = {m["llm_calls_made"]}`, `adjudications_made = {m["adjudications_made"]}`).
> Ba cột `HUMAN_DECISION`, `HUMAN_GOLD`, `REVIEW_NOTE` để trống có chủ đích.
> **Người duyệt bắt buộc phải nghe audio.**

---

## 1. Vì sao gói này quan trọng hơn 83 mục train/dev còn lại

Benchmark là thước đo. Nếu benchmark sai, mọi con số đánh giá Curator sau này đều vô nghĩa —
và cái sai đó sẽ không bao giờ lộ ra, vì chính benchmark là thứ dùng để phát hiện sai.

Hiện trạng cụ thể: **`gov_013_pm_qna_ly_tiet_hanh_2023` không có một cặp nào trong GOLD cuối
cùng.** Sự kiện này có đúng 2 segment, và cả 2 đều dính field rủi ro Stage C không chứng minh
được. Benchmark vì thế đang đứng trên 2/3 sự kiện và nghiêng hẳn về lời điều hành phiên họp
của một chủ tọa. **Hai mục `gov_013` trong gói này (số thứ tự {", ".join(str(r["review_order"]) for r in records if "gov_013" in r["sample_id"])})
là hai mục đáng giá nhất — duyệt xong là khôi phục được cả một sự kiện benchmark.**

`gov_002_qh6_open_2023::u0026` (vụ `101/2023/QH15`) **không nằm trong gói này** — nó thuộc split
`dev`, nên vẫn ở lại hàng đợi thủ công chung tại `gold_stage_c/manual_review_remaining.jsonl`.

---

## 2. Trong gói có gì

| File | Dùng để |
|---|---|
| `benchmark_review.csv` | Mở bằng Excel/Google Sheets và điền trực tiếp. Đây là file làm việc chính. |
| `benchmark_review.jsonl` | Cùng nội dung, đầy đủ metadata, để nạp lại bằng script. |
| `audio_clips/*.flac` | {m["items"]} đoạn audio đã cắt sẵn theo từng mục. |
| `benchmark_review_manifest.json` | Số liệu và kết quả kiểm tra của gói. |

Cột `start_ms`/`end_ms` là giá trị **nguyên văn** từ bản ghi Stage C, để đối chiếu ngược.
Với các dòng dạng cửa sổ (`::wNNN`) đó là khoảng của **file cha**, nên nhìn sẽ thấy lạ
(ví dụ `0 – 896360`). Mốc thật trong file là `segment_start_ms`/`segment_end_ms`. Nhưng
thực tế **không cần dùng tới cả hai** — clip đã cắt sẵn đúng đoạn rồi.

Tên clip = `sample_id` với `::` đổi thành `__` (vì `:` không hợp lệ trong tên file trên nhiều
hệ thống). Cột `audio_clip` trong CSV ghi sẵn đúng tên file.

### Clip được cắt thế nào

Đoạn cần duyệt **+2 giây trước +2 giây sau**, cắt trực tiếp từ `audio_selected_v2/` —
bộ audio đã bỏ lời dẫn phóng viên. Vùng đệm bị kẹp lại trong đúng file đó, nên **không có
cách nào clip chạm vào phần narration đã bị loại bỏ**. FLAC 16 kHz mono PCM_24, giữ nguyên
không nén mất dữ liệu, giống hệt bản gốc. Audio gốc không bị sửa gì.

Một số clip có vùng đệm bằng 0: đoạn cần duyệt đã chiếm trọn file (hai mục `gov_013`) hoặc
bắt đầu ngay ở giây 0 (`gov_021::w000`). Đó là đúng, không phải lỗi cắt.

---

## 3. Cách điền — ba cột cuối

### `HUMAN_DECISION` — chọn đúng một giá trị

| Giá trị | Nghĩa |
|---|---|
| `ACCEPT_GEMINI` | Cột GEMINI khớp với audio. Dùng nguyên văn làm GOLD. |
| `ACCEPT_RAW` | Cột RAW mới đúng, Gemini sửa sai. |
| `ACCEPT_OFFICIAL` | Cột OFFICIAL khớp audio (chỉ khi có OFFICIAL). |
| `EDIT` | Không cột nào đúng hoàn toàn → **bắt buộc** gõ bản đúng vào `HUMAN_GOLD`. |
| `DROP` | Đoạn không dùng được (nhiễu, chồng tiếng, cắt cụt). Loại khỏi benchmark. |
| `UNCLEAR` | Nghe đi nghe lại vẫn không phân định được. Ghi lý do vào `REVIEW_NOTE`. |

`UNCLEAR` là một câu trả lời hợp lệ và hữu ích. Đoán bừa còn tệ hơn nhiều so với thừa nhận
không nghe rõ — vì đoán bừa sẽ lặng lẽ trở thành "chân lý" của benchmark.

### `HUMAN_GOLD`
Chỉ điền khi `HUMAN_DECISION = EDIT`. Gõ **đúng những gì người nói đã nói**, kể cả khi nghe
lủng củng. Đây là bản ghi lời nói, không phải bản biên tập cho đẹp.

### `REVIEW_NOTE`
Tự do. Bắt buộc khi chọn `UNCLEAR` hoặc `DROP`.

---

## 4. Bốn quy tắc không được phá

1. **Nghe trước, đọc sau.** Mở clip trước khi đọc cột GEMINI. Đọc trước sẽ khiến tai nghe ra
   thứ mắt vừa thấy — đây là hiệu ứng có thật và rất mạnh.
2. **Không chép từ văn bản chính thức.** Cột OFFICIAL là kịch bản soạn trước, người nói
   thường xuyên nói khác đi, thêm bớt, đảo ý. Chỉ chọn `ACCEPT_OFFICIAL` khi **tai** xác nhận.
3. **Không suy ra tên riêng.** Nếu không nghe rõ tên người/địa danh, đừng dựa vào việc "chức
   danh đó thời điểm đó là ai". Đó chính là loại lỗi Stage C từ chối tự quyết và đẩy sang đây.
4. **Không hỏi AI.** Không dán đoạn này vào ChatGPT/Gemini/Claude để nhờ phân xử. Mục đích của
   gói này là đưa **bằng chứng con người** vào dataset. Một câu trả lời từ mô hình ở đây chỉ
   làm ô nhiễm chính thứ dùng để chấm điểm mô hình.

---

## 5. Thứ tự duyệt và ý nghĩa từng nhóm

Danh sách đã được sắp theo mức rủi ro. Cứ duyệt từ trên xuống.

| Nhóm | Mục | Câu hỏi cốt lõi |
|---|---|---|
| `PERSON_NAME` | {m["priority_buckets"].get("PERSON_NAME", 0)} | Tên riêng đó đọc là gì? Gemini đã viết hoa + thêm dấu — đúng hay đoán? |
| `NUMBER` | {m["priority_buckets"].get("NUMBER", 0)} | Con số đọc ra là bao nhiêu? Chú ý `mươi/mười`, `tư/bốn`, `lăm/năm`. |
| `DATE` | {m["priority_buckets"].get("DATE", 0)} | Ngày/tháng/năm có được đọc đủ không, hay Gemini bổ sung? |
| `ORGANIZATION` | {m["priority_buckets"].get("ORGANIZATION", 0)} | Tên cơ quan Gemini thêm/bớt có thật sự được đọc? |
| `BOUNDARY` | {m["priority_buckets"].get("BOUNDARY", 0)} | Từ ở mép đoạn thuộc đoạn này hay đoạn kế bên? |
| `OTHER` | {m["priority_buckets"].get("OTHER", 0)} | Xem `remaining_risk` và `review_question`. |

Một mục có thể mang nhiều cờ; nó được xếp theo cờ nặng nhất. Cột `remaining_risk` liệt kê
đầy đủ — **phải giải quyết hết mọi cờ của mục đó** thì mục mới coi là xong.

Cờ còn lại trên toàn gói:

| Cờ | Số mục |
|---|---|
{rows(m["remaining_flag_counts"])}

Lưu ý: **không có mục `DOCUMENT_CODE` nào trong benchmark.** Cả 8 mục mã văn bản đều nằm ở
train/dev.

---

## 6. Danh sách công việc

| # | Nhóm | sample_id | Clip | Cờ còn lại |
|---|---|---|---|---|
{listing}

---

## 7. Xong rồi thì sao

Lưu CSV **giữ nguyên tên cột và tên file**, đặt cạnh bản gốc. Bước kế tiếp sẽ đọc lại file
đã điền, gộp `HUMAN_GOLD` vào GOLD với provenance `human_audio_verified`, rồi dựng lại
`final_benchmark.jsonl`.

Chưa có gì được huấn luyện. Chưa có benchmark mới nào được tạo. Việc đó chỉ bắt đầu **sau khi**
gói này được duyệt xong.
"""
    (OUT / "BENCHMARK_REVIEW_GUIDE.md").write_text(md, encoding="utf-8")


def main() -> int:
    now = datetime.now(timezone.utc).isoformat()
    rows = [json.loads(l) for l in (STAGE_C / "manual_review_remaining.jsonl")
            .read_text(encoding="utf-8").splitlines() if l.strip()]
    items = [r for r in rows if r["dataset_split"] == SPLIT]
    if not items:
        print("no benchmark manual items", file=sys.stderr)
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    CLIPS.mkdir(parents=True, exist_ok=True)

    items.sort(key=lambda r: (rank(r["unresolved_flags"])[0],
                              -len(r["unresolved_flags"]), r["sample_id"]))

    records, clip_ms_total = [], 0
    for order, r in enumerate(items, 1):
        prio, label = rank(r["unresolved_flags"])
        # Stage C phrased its question from the first unresolved flag; here the row is
        # sorted on its heaviest flag, so ask about that one instead - otherwise the
        # priority column and the question disagree and the reviewer trusts neither.
        top = next((f for f, lb in PRIORITY if lb == label and f in r["unresolved_flags"]),
                   r["unresolved_flags"][0])
        question = QUESTIONS.get(top, r["suggested_review_question"])
        if "{" in question:
            question = r["suggested_review_question"]
        # audio_selected/ and audio_selected_v2/ are byte-identical wherever both exist;
        # v2 is the narration-free canonical set, so the pack addresses v2 only.
        src_rel = r["audio_path"].replace("/audio_selected/", "/audio_selected_v2/")
        src = REPO_ROOT / src_rel

        # Windowed rows carry the PARENT span in start_ms/end_ms; local_* are the real
        # in-file offsets. Cut from local_*, or the record addresses the wrong audio.
        lo = r["local_start_ms"] if r.get("local_start_ms") is not None else r["start_ms"]
        hi = r["local_end_ms"] if r.get("local_end_ms") is not None else r["end_ms"]

        info = sf.info(str(src))
        sr, n_frames = info.samplerate, info.frames
        dur_ms = int(round(n_frames * 1000 / sr))
        # Clamping to this file IS the narration guarantee: everything the narration pass
        # removed lives outside audio_selected_v2, so a clip inside it cannot reach it.
        c_lo = max(0, lo - PAD_MS)
        c_hi = min(dur_ms, hi + PAD_MS)
        f0 = int(round(c_lo * sr / 1000))
        f1 = min(n_frames, int(round(c_hi * sr / 1000)))

        with sf.SoundFile(str(src)) as fh:
            fh.seek(f0)
            data = fh.read(f1 - f0, dtype="int32", always_2d=True)
        clip = CLIPS / f"{r['sample_id'].replace('::', '__')}.flac"
        sf.write(str(clip), data, sr, format="FLAC", subtype=info.subtype)

        clip_ms = int(round((f1 - f0) * 1000 / sr))
        clip_ms_total += clip_ms
        records.append({
            "review_order": order,
            "priority_rank": prio,
            "priority_reason": label,
            "sample_id": r["sample_id"],
            "source_event_id": r["source_event_id"],
            "dataset_split": r["dataset_split"],
            "audio_path": src_rel,
            "start_ms": r["start_ms"],
            "end_ms": r["end_ms"],
            "segment_start_ms": lo,
            "segment_end_ms": hi,
            "review_clip_path": str(clip.relative_to(REPO_ROOT)),
            "clip_start_ms": c_lo,
            "clip_end_ms": c_hi,
            "clip_duration_ms": clip_ms,
            "pad_before_ms": lo - c_lo,
            "pad_after_ms": c_hi - hi,
            "text_raw": r["text_raw"],
            "gemini_candidate": r["gemini_audio_candidate"],
            "official_candidate": r["official_text_candidate"],
            "risk_flags": r["risk_flags"],
            "resolved_by_stage_c": r["resolved_by_stage_c"],
            "remaining_risk_flags": r["unresolved_flags"],
            "suggested_review_question": question,
            "stage_c_suggested_question": r["suggested_review_question"],
            "reason_manual_review": r["reason_manual_review"],
            "gold_raw_length_ratio": r["gold_raw_length_ratio"],
            "audio_verdict": r["audio_verdict"],
            "speaker": r["speaker"],
            "source_url": r["source_url"],
            "official_source_url": r["official_source_url"],
            "current_status": "MANUAL_REVIEW",
            "HUMAN_DECISION": None,
            "HUMAN_GOLD": None,
            "REVIEW_NOTE": None,
        })

    (OUT / "benchmark_review.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")

    cols = ["review_order", "priority_reason", "sample_id", "source_event_id",
            "start_ms", "end_ms", "segment_start_ms", "segment_end_ms",
            "RAW", "GEMINI", "OFFICIAL", "remaining_risk",
            "review_question", "audio_clip", "clip_duration_s",
            "HUMAN_DECISION", "HUMAN_GOLD", "REVIEW_NOTE"]
    # utf-8-sig so Excel opens Vietnamese diacritics correctly without an import dialog.
    with (OUT / "benchmark_review.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, quoting=csv.QUOTE_ALL)
        w.writeheader()
        for r in records:
            w.writerow({
                "review_order": r["review_order"],
                "priority_reason": r["priority_reason"],
                "sample_id": r["sample_id"],
                "source_event_id": r["source_event_id"],
                "start_ms": r["start_ms"],
                "end_ms": r["end_ms"],
                "segment_start_ms": r["segment_start_ms"],
                "segment_end_ms": r["segment_end_ms"],
                "RAW": r["text_raw"],
                "GEMINI": r["gemini_candidate"],
                "OFFICIAL": r["official_candidate"] or "",
                "remaining_risk": " | ".join(r["remaining_risk_flags"]),
                "review_question": r["suggested_review_question"],
                "audio_clip": Path(r["review_clip_path"]).name,
                "clip_duration_s": round(r["clip_duration_ms"] / 1000, 2),
                "HUMAN_DECISION": "", "HUMAN_GOLD": "", "REVIEW_NOTE": "",
            })

    flag_counts = Counter(f for r in records for f in r["remaining_risk_flags"])
    events = Counter(r["source_event_id"] for r in records)
    prio_counts = Counter(r["priority_reason"] for r in records)

    # ---------------------------------------------------------------- validation
    bad_split = [r["sample_id"] for r in records if r["dataset_split"] != SPLIT]
    src_by_id = {r["sample_id"]: r for r in rows}
    text_mismatch = [r["sample_id"] for r in records
                     if r["text_raw"] != src_by_id[r["sample_id"]]["text_raw"]
                     or r["gemini_candidate"] != src_by_id[r["sample_id"]]["gemini_audio_candidate"]
                     or r["official_candidate"] != src_by_id[r["sample_id"]]["official_text_candidate"]]
    ts_mismatch = [r["sample_id"] for r in records
                   if r["start_ms"] != src_by_id[r["sample_id"]]["start_ms"]
                   or r["end_ms"] != src_by_id[r["sample_id"]]["end_ms"]]
    prefilled = [r["sample_id"] for r in records
                 if r["HUMAN_DECISION"] or r["HUMAN_GOLD"] or r["REVIEW_NOTE"]]

    decode_fail, clip_short = [], []
    for r in records:
        p = REPO_ROOT / r["review_clip_path"]
        try:
            out = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(p), "-f", "null", "-"],
                capture_output=True, text=True, timeout=120)
            if out.returncode != 0 or out.stderr.strip():
                decode_fail.append(r["sample_id"])
                continue
            i = sf.info(str(p))
            got = int(round(i.frames * 1000 / i.samplerate))
            if abs(got - r["clip_duration_ms"]) > 20 or got <= 0:
                clip_short.append(r["sample_id"])
        except Exception as exc:                                       # noqa: BLE001
            decode_fail.append(f"{r['sample_id']}: {type(exc).__name__}")

    gates = {
        "non_benchmark_items": len(bad_split),
        "train_or_dev_items_included": len(bad_split),
        "text_mutated": len(text_mismatch),
        "timestamps_not_mapping_back": len(ts_mismatch),
        "clips_failing_decode": len(decode_fail),
        "clips_wrong_duration": len(clip_short),
        "human_gold_prefilled": len(prefilled),
    }
    ok = all(v == 0 for v in gates.values())

    manifest = {
        "pack": "government_benchmark_review_v1",
        "runner_version": RUNNER,
        "built_at": now,
        "llm_calls_made": 0,
        "adjudications_made": 0,
        "source": "gold_stage_c/manual_review_remaining.jsonl",
        "filter": {"dataset_split": SPLIT},
        "items": len(records),
        "unique_benchmark_events": len(events),
        "events": dict(events.most_common()),
        "audio_review_seconds": round(clip_ms_total / 1000, 2),
        "audio_review_minutes": round(clip_ms_total / 60000, 2),
        "clip_padding_ms": {"before": PAD_MS, "after": PAD_MS,
                            "clamped_to_narration_free_clip": True},
        "remaining_flag_counts": dict(flag_counts.most_common()),
        "priority_buckets": dict(prio_counts.most_common()),
        "gov_002_u0026_in_this_pack": any(
            r["sample_id"] == "gov_002_qh6_open_2023::u0026" for r in records),
        "validation": {**gates, "detail": {
            "text_mutated": text_mismatch, "timestamps_not_mapping_back": ts_mismatch,
            "clips_failing_decode": decode_fail, "clips_wrong_duration": clip_short}},
        "outputs": {
            "benchmark_review.jsonl": len(records),
            "benchmark_review.csv": len(records),
            "audio_clips": len(list(CLIPS.glob("*.flac"))),
        },
        "BENCHMARK_REVIEW_PACK_READY": ok,
    }
    tmp = (OUT / "benchmark_review_manifest.json").with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OUT / "benchmark_review_manifest.json")
    write_guide(manifest, records)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
