#!/usr/bin/env python3
"""Render GOVERNMENT_BENCHMARK_V1.md from the frozen manifest.

Kept separate from the freeze step so regenerating the document can never rewrite - and
therefore never re-checksum - the frozen benchmark itself.
"""
from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT = REPO_ROOT / "Finetune/curator_finetune/data/government_v1/benchmark_v1"
M = json.loads((OUT / "government_benchmark_v1_manifest.json").read_text(encoding="utf-8"))


def rows(d: dict) -> str:
    return "\n".join(f"| `{k}` | {v} |" for k, v in d.items()) or "| — | — |"


c, t, q, v, h = M["composition"], M["totals"], M["quality"], M["validation"], M["human_review"]
ev = "\n".join(
    f"| `{k}` | {d['pairs']} | {d['hours']} | {', '.join(d['styles'])} | {', '.join(d['speakers'])} |"
    for k, d in M["by_event"].items())
gates = "\n".join(f"| {k.replace('_', ' ')} | {v[k]} |"
                  for k in v if k != "detail")
flagged = q["coverage_flagged_pairs"]

FLAGGED_BLOCK = "" if not flagged else """Cặp này có **10 token liên tiếp** trong GOLD mà RAW hoàn toàn không có:

> *"lộc và một số dự án khác dĩ nhiên là"*

Nguyên nhân là thiết kế gói review của chính tôi: clip được đệm ±2 giây, mà `w009` kết thúc ở
419 910 ms còn `w010` bắt đầu đúng tại đó. Người duyệt nghe được phần đệm và xác nhận đúng —
bản ghi **không sai**. Nhưng đoạn đuôi đó **trùng nguyên văn với đầu GOLD của `w010`**, nên:

* nội dung này bị tính hai lần trong benchmark;
* cặp `w009` yêu cầu mô hình sinh ra 10 từ không hề có trong input RAW của nó.

Cặp vẫn được giữ lại theo đúng chỉ đạo, và được đánh dấu sẵn `coverage_flag =
"RAW_COVERAGE_INSERTION"` để lọc bằng một dòng lệnh. **Đề xuất:** cắt đuôi GOLD của `w009` tại
`"...Tân Phú - Bảo Lộc."` — bỏ đúng 7 từ trùng, không đụng gì khác. Việc này cần bạn quyết,
tôi không tự sửa GOLD."""

md = f"""# Government Benchmark V1 — FROZEN

**Version:** `{M["benchmark_version"]}` · **Frozen:** {M["frozen_at"]} · **Immutable:** {str(M["immutable"]).lower()}
**Split authority:** `{M["split_version"]}` (unchanged) · **LLM calls in this step: {M["llm_calls_made"]}**

```
SHA256  {M["sha256"]["government_benchmark_v1.jsonl"]}  government_benchmark_v1.jsonl
```

---

## 1. Composition

| Nguồn | Cặp |
|---|---|
| Stage C — chấp nhận tất định | {c["from_stage_c_deterministic"]} |
| Human audio review V1 | {c["from_human_audio_review"]} |
| **Tổng** | **{c["total_pairs"]}** |

| | |
|---|---|
| Pairs | **{t["pairs"]}** |
| Hours | **{t["hours"]}** |
| Events | **{t["events"]}** |
| Speakers | {len(t["speakers"])} |
| RAW words / GOLD words | {t["raw_words"]} / {t["gold_words"]} |

### Theo sự kiện

| Event | Cặp | Giờ | Style | Người nói |
|---|---|---|---|---|
{ev}

`gov_013_pm_qna_ly_tiet_hanh_2023` **đã được khôi phục**: {M["gov_013_restored"]["pairs"]} cặp.
Trước bước này sự kiện đó có **0** cặp trong GOLD, benchmark chỉ đứng trên 2/3 sự kiện.

### Theo provenance

| `gold_source` | Cặp |
|---|---|
{rows(M["by_gold_source"])}

### Theo style / class / người nói

| | |
|---|---|
{rows(M["by_speech_style"])}
{rows(M["by_transcript_class"])}
{rows(M["by_speaker_pairs"])}

---

## 2. Human audio review

| | |
|---|---|
| Mục đã duyệt | {h["items_reviewed"]} |
| Audio đã nghe | {h["audio_minutes_reviewed"]} phút |
| Quyết định | {", ".join(f"{k} = {n}" for k, n in h["decisions"].items())} |
| Tỷ lệ chấp nhận | {h["accept_rate"]:.0%} |

Ghi chú người duyệt: *"{h["note"]}"*

`HUMAN_GOLD` được sao chép **nguyên byte** từ `gemini_audio_candidate`. Script kiểm tra lại
đúng điều đó theo hai hướng — so với gói review và so với bản Stage B đã lưu — cả hai đều
**0 sai lệch**. Không có chuẩn hoá, không có sửa dấu câu, không có viết hoa lại.

Tỷ lệ chấp nhận 100% nhất quán với cổng kiểm định Stage B (24/24 mẫu, 0% bất đồng lớn).
Hệ quả cần ghi nhận: ở những chỗ RAW và Gemini khác nhau, benchmark giờ lấy quy ước chính
tả/định dạng của Gemini làm chuẩn — chữ số dạng `2022` thay vì `hai ngàn hai mươi hai`,
viết hoa tên riêng, chấm phẩy. Đó là chuẩn hợp lý cho một benchmark sửa lỗi ASR, nhưng nó là
một lựa chọn, không phải sự thật hiển nhiên.

---

## 3. Chất lượng

| | |
|---|---|
| RAW→GOLD WER | {q["raw_to_gold_wer"]} |
| RAW→GOLD CER | {q["raw_to_gold_cer"]} |
| Identity rate | {q["identity_rate"]} |
| gold/raw p50 | {q["gold_raw_ratio_p50"]} |
| gold/raw p95 | {q["gold_raw_ratio_p95"]} |
| gold/raw max | {q["gold_raw_ratio_max"]} |

WER ở đây là **khoảng cách sửa lỗi**, không phải độ chính xác của mô hình nào.

| Loại sửa | Cặp |
|---|---|
{rows(q["correction_counts"])}

Benchmark khó hơn tập tổng thể (WER 0.0879 so với 0.0629 toàn bộ GOLD) vì tỷ trọng
`spontaneous_qna` cao hơn hẳn — đúng như mong muốn của một tập đánh giá.

### Một cặp cần biết trước khi dùng: `{flagged[0] if flagged else "—"}`

{FLAGGED_BLOCK}

---

## 4. Validation

| Gate | Kết quả |
|---|---|
{gates}

Không có cặp nào chồng thời gian trong cùng một file audio, nên không có giây audio nào bị
tính hai lần.

### Không bị thay đổi bởi bước này

{chr(10).join("- `" + p + "`" for p in M["unchanged_by_this_step"])}

Hàng đợi duyệt thủ công train/dev còn lại ({104 - h["items_reviewed"]} mục) nguyên vẹn.

---

## 5. Output

| File | Bản ghi |
|---|---|
{rows(M["outputs"])}
| `government_benchmark_v1_manifest.json` | 1 |
| `SHA256SUMS` | 2 |
| `GOVERNMENT_BENCHMARK_V1.md` | 1 |

---

# GOVERNMENT_BENCHMARK_V1_FROZEN = {str(M["GOVERNMENT_BENCHMARK_V1_FROZEN"]).lower()}

Chưa huấn luyện gì. Chưa đánh giá gì.
"""

(OUT / "GOVERNMENT_BENCHMARK_V1.md").write_text(md, encoding="utf-8")
print(f"wrote {OUT / 'GOVERNMENT_BENCHMARK_V1.md'}")
