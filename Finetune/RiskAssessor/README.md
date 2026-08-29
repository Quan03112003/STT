# Risk Assessor V2.3 — ACTIVE

Chấm **P(Need-Curator)** cho từng đoạn transcript sau PhoWhisper. Đoạn nào `P >= 0,29` mới
được gửi sang DeepSeek Curator; còn lại giữ nguyên text thô. Mục tiêu là **giảm số lần gọi
DeepSeek mà không mất chất lượng**, không phải "phát hiện lỗi".

| | |
|---|---|
| **Model nền** | `Qwen/Qwen2.5-3B-Instruct` |
| **Bản được chọn** | `risk_assessor_v2_3` (`khiemkk/risk-assessor-qwen3b-v23` v1) |
| **Cách finetune** | QLoRA 4-bit · r=16 · max_len=384 · 3 epoch · 6 đầu phân loại đa nhiệm · 9.544 train / 2.478 dev |
| **LoRA** | [`model/lora/adapter_model.safetensors`](model/lora/adapter_model.safetensors) — sha256 `039182071b7373a2…` |
| **heads.pt** | [`model/heads.pt`](model/heads.pt) — sha256 `fc184deeecdffdaf…` (132 KB, **được Git theo dõi**) |
| **tokenizer** | [`model/tokenizer/`](model/tokenizer/) |
| **Ngưỡng đóng băng** | [`configs/frozen_threshold.json`](configs/frozen_threshold.json) → **0,29** |
| **Config train** | [`configs/train_config.json`](configs/train_config.json) |
| **Deploy** | Modal `concainit452005` / env `main` · app `p034-risk-assessor-v23` · class `RiskAssessorV23` · **L4** |
| **Gọi từ production** | `src/services/risk_assessor_router.py` → `src/services/modal_risk_assessor.py`, gọi từ `src/agents/nodes/curator.py`; bật bằng `CURATOR_RISK_ROUTER_ENABLED` |

## Ngưỡng 0,29 đến từ đâu

**Không bao giờ hardcode.** `src/config.py:curator_risk_router_threshold_path` trỏ vào
`configs/frozen_threshold.json`; thiếu file hoặc file hỏng thì router từ chối chạy chứ không
đoán bừa.

- Quy tắc chọn: `call_rate` thấp nhất còn giữ `quality_retained >= 0,95`.
- Tập chọn ngưỡng: n=281 (88 government_measured + 193 fleurs_measured).
- **Loại trừ** workshop (để dành cho đối đầu V2.1-vs-V2.3) và **chưa từng dùng** `government_benchmark_v1`.

Tại 0,29 trên tập chọn ngưỡng: `quality_retained` 0,967 · `call_reduction` 0,281 · precision 0,683 · recall 0,857.

## Benchmark cuối

[`benchmarks/router_v23/`](benchmarks/router_v23/) — `selection_sweep.json` (quét ngưỡng),
`govbench_result.json`, `workshop_head_to_head.json`, cùng danh sách FP/FN từng đoạn.

Trên `government_benchmark_v1` (77 đoạn, **chạy đúng một lần**):

| | |
|---|---|
| raw WER | 0,0889 |
| DeepSeek toàn bộ | 0,0710 |
| **định tuyến ở 0,29** | **0,0710** — `quality_retained` = 1,0 |
| giảm số lần gọi | 18,2 % |
| recall `need_curator` | 1,00 (precision 0,476) |
| tụt hạng nghiêm trọng | 0 |

## ⚠️ Điều cần biết khi đọc số này

`need_curator` trả lời câu **"DeepSeek có làm giảm WER đoạn này không"**, KHÔNG phải
**"đoạn này có lỗi không"**. Hai câu khác nhau. Kiểm chứng shadow trên mẫu 12 đoạn có kiểm soát:
đoạn `"me mô ri"` cho `needs_correction_prob = 0,999994` nhưng `need_curator_prob = 0,047` —
tức là bị giữ nguyên. Trên mẫu đó router bỏ sót 5/7 đoạn có lỗi ASR rõ ràng.

Điều này **không mâu thuẫn** với `quality_retained = 1,0`: giữ nguyên một đoạn mà DeepSeek
cũng không sửa được thì không mất chất lượng. Nhưng nếu ai đó muốn dùng router làm **bộ phát
hiện lỗi** cho UI, đầu đúng là `needs_correction`, không phải `need_curator`.

## Datasets

| Vai trò | Đường dẫn | Ghi chú |
|---|---|---|
| TRAIN | `Finetune/_shared/corpus/risk_assessor_v2_3/train.jsonl` | gitignore (14 MB) |
| DEV | `Finetune/_shared/corpus/risk_assessor_v2_3/dev.jsonl` | gitignore (3,9 MB) |
| **GOLDEN / EVAL** | [`datasets/eval/government_benchmark_v1.jsonl`](datasets/eval/government_benchmark_v1.jsonl) | 77 đoạn, nhãn vàng chính phủ |
| EVAL rút gọn | [`datasets/eval/gov_benchmark_77.jsonl`](datasets/eval/gov_benchmark_77.jsonl) | bản đóng gói cho suy luận Kaggle |
| Gói nhãn V2 | [`datasets/train/risk_assessor_v2/`](datasets/train/risk_assessor_v2/) | nhãn + báo cáo gán nhãn + hàng đợi duyệt |
| Số liệu tổng hợp | [`datasets/train/risk_number_synthetic_v1/`](datasets/train/risk_number_synthetic_v1/) | |
| Hiệu chuẩn router | [`datasets/router_calibration/`](datasets/router_calibration/) | có cột confidence PhoWhisper |

Kho dữ liệu thô (audio chính phủ + FLEURS + nhãn trung gian, ~1,8 GB) nằm ở
`Finetune/_shared/corpus/` và **không vào Git**.

## Dựng lại

```bash
modal profile activate concainit452005
.venv/bin/python scripts/upload_risk_assessor_v23_modal.py
modal deploy src/modal/risk_assessor_v23.py
```

Trọng số nằm trên **Modal Volume** `p034-risk-assessor-models:/risk_assessor_v23`. Script upload
chốt sha256 của cả `lora/`, `heads.pt` và `tokenizer/` rồi **từ chối đẩy nếu lệch** — ngưỡng 0,29
được đóng băng TRÊN CHÍNH bộ trọng số này, đẩy nhầm checkpoint khác là ngưỡng mất ý nghĩa.

## Bản cũ

`risk_assessor_v1` → `v2` → `v2_1` → `v2_2` → **`v2_3`**. Dữ liệu từng bước còn trong
`Finetune/_shared/corpus/risk_assessor_v*` (gitignore). Router theo confidence đời trước
(`curator_router_enabled`, mặc định TẮT) đọc ngưỡng từ
`Finetune/_archive/curator/runs/curator_router_benchmark_v1/confidence_threshold.json`.
