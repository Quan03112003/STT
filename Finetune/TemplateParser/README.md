# TemplateParser Qwen V5 — ACTIVE

Đọc mẫu biên bản Word, quyết định ô nào là chỗ trống cần điền và nó thuộc trường nào.

| | |
|---|---|
| **Model nền** | `Qwen/Qwen3-4B-Instruct-2507` |
| **Bản được chọn** | `checkpoint-77` (chọn trên DEV, trước khi chạy Golden) |
| **Cách finetune** | LoRA · 1 epoch · batch 1 × accum 8 · lr 2e-5 · seed 42 |
| **Artifact** | [`model/adapter_model.safetensors`](model/adapter_model.safetensors) — sha256 `d18ebf311f6b7f25…` |
| **Config đóng băng** | [`configs/MODEL_LOCK.json`](configs/MODEL_LOCK.json) · [`configs/MODEL_MANIFEST.json`](configs/MODEL_MANIFEST.json) |
| **Ngưỡng** | Không có — model trả nhãn rời rạc, không sinh điểm tin cậy. Bằng chứng: [`benchmarks/golden_v1/frozen_threshold.json`](benchmarks/golden_v1/frozen_threshold.json) |
| **Deploy** | Modal `concainit452005` / env `main` · app `p034-templateparser-v5` · class `TemplateParserV5` · T4 |
| **Gọi từ production** | `src/services/modal_templateparser_v5.py`, bật bằng `TEMPLATE_PARSER_BACKEND=qwen_v5` |

## GOLDEN DATASETS

| Vai trò | Đường dẫn | Số hàng |
|---|---|---|
| **GOLDEN / benchmark input** | [`benchmarks/golden_v1/templateparser_benchmark_v1.jsonl`](benchmarks/golden_v1/templateparser_benchmark_v1.jsonl) | 34 (33 dương, 1 âm) |
| Hợp đồng nhãn | [`benchmarks/golden_v1/label_contract.json`](benchmarks/golden_v1/label_contract.json) | 36 khoá field_key |
| TRAIN / DEV | **Không có trong repo.** Xem cảnh báo bên dưới. |

## FINAL BENCHMARK

[`benchmarks/golden_v1/`](benchmarks/golden_v1/) — bộ đầy đủ: input, `predictions.jsonl`,
`errors.jsonl`, `templateparser_result.json`, `REPORT.md`, `label_contract.json`,
`frozen_threshold.json`, `_raw_eval_contract_v1.json`.

Lần chạy bị thay thế: [`history/superseded_2026-08-29_run1/`](history/superseded_2026-08-29_run1/).

## ⚠️ CẢNH BÁO — đọc trước khi tin model này

Benchmark cuối **tự nó ghi nhận model đang hỏng nặng ở production**:

| Chỉ số | Giá trị |
|---|---|
| Schema hợp lệ | 33/34 (0,971) |
| Phát hiện chỗ trống (`is_placeholder`) F1 | 0,921 |
| **`field_key` đúng chính xác** | **0,0000** |
| **`field_key` nằm trong từ vựng hợp đồng** | **0,0000** (33/34 hàng trả nhãn ngoài hợp đồng) |
| **Gọi cả lô đúng kiểu production** | **THẤT BẠI — 0/34 hàng trả về** |

Nghĩa là: model **tìm được chỗ trống**, nhưng **gọi tên trường bằng một không gian nhãn tiếng
Anh khác hẳn** (`meeting_time` thay vì `ngay_hop`), và một hàng sai JSON làm hỏng cả lô.

Trong `.env` hiện tại: `TEMPLATE_PARSER_BACKEND=qwen_v5` **và** `TEMPLATE_PARSER_FALLBACK_DEEPSEEK=false`
— tức là không có đường lui. Đây là **cấu hình runtime, không phải việc của dọn dẹp này**; ghi ở đây
để người sau không phải đi tìm.

Nguyên nhân đã truy được (`templateparser_result.json` → `why_gold_and_model_diverged`):
checkpoint-77 **được huấn luyện trên một corpus khác** với bộ V5 nằm cạnh Golden này —
77 bước × accum 8 ≈ 610 ví dụ, trong khi bộ V5 chỉ có 367 hàng TRAIN, và
`QWEN_V5_DATA_LOCK.json` ghi `training_launched=false`. **Corpus đó không có ở đâu trong repo.**

Hệ quả: không kiểm được rò rỉ giữa Golden và dữ liệu thật sự đã huấn luyện checkpoint-77.

## Giới hạn của chính benchmark

Trạng thái tự khai: `DEVELOPMENT_ONLY`.

- n=34 với **đúng một hàng âm** → không đo được độ đặc hiệu.
- 22/34 hàng là `SOURCE_DERIVED_RECONSTRUCTION`, không phải tài liệu thật.
- Phủ 19/36 khoá, ~1 hàng/khoá → số liệu theo lớp không có trọng lượng thống kê.
- Không rò rỉ ở mọi trục cứng (fingerprint / model_input / filename / template family) **so với
  bộ TRAIN-DEV nằm cạnh** — nhưng không so được với corpus đã thật sự huấn luyện model.

## Dựng lại

```bash
modal profile activate concainit452005
.venv/bin/python scripts/upload_templateparser_v5_modal.py
modal deploy src/modal/templateparser_v5.py
```

Trọng số nằm trên **Modal Volume** `p034-templateparser-models:/templateparser_v5`.
Script upload tự đối chiếu sha256 và **từ chối đẩy** nếu lệch.

## REJECTED / LEGACY EVALUATIONS

- [`history/superseded_2026-08-29_run1/`](history/superseded_2026-08-29_run1/) — lần chạy đầu ngày
  29/08, thay bằng bản trong `benchmarks/golden_v1/`.
- [`history/trainer_state.json`](history/trainer_state.json), `history/training_args.bin` — siêu tham số
  khôi phục từ checkpoint. `optimizer.pt` / `rng_state.pth` (67,7 MB) đã xoá: chỉ dùng để train tiếp.
