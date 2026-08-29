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

## Đã từng hỏng, và vì sao (30/08/2026)

Bản deploy trước ngày 30/08 trả `field_key` **tiếng Anh** (`meeting_date` thay vì `ngay_hop`)
và bịa ra `field_type` ngoài enum (`date_time`, `duration`) làm chết cả lô 34 hàng.

**Không phải lỗi dataset, không phải lỗi model.** `Qwen_V5_Train_FINAL.csv` (611 hàng,
sha256 `25bea53b…`, khớp đúng `train_sha256` trong `history/QWEN_V5_TRAIN_RESULT.json`) đã
dùng đúng hợp đồng production: `gold_field_key` tiếng Việt, `person_role` = `MEETING_CHAIR`…

Lỗi nằm ở **prompt lúc phục vụ khác prompt lúc train**:

| | Lúc train (notebook Kaggle) | Bản deploy cũ |
|---|---|---|
| system prompt | tiếng Việt, **kèm 35 canonical key** | *không có* |
| user message | `Candidate từ DOCX scanner:\nraw=…` | chỉ thị tiếng Anh + JSON blob |
| `field_type` | suy tất định từ `V5_FIELD_REGISTRY` | model phải tự nghĩ ra |

LoRA rơi ra ngoài phân bố huấn luyện → tiên nghiệm base Qwen thắng → tên trường tiếng Anh.
`field_type` thì model **chưa từng phải tự sinh** lúc train, nên nó bịa ngoài enum.

Đã chép nguyên văn hợp đồng prompt lúc train vào `src/modal/templateparser_v5.py`
(`SYSTEM_PROMPT` + `_user_text`), đối chiếu **khớp từng byte** với notebook train lưu ở
`history/templateparser-qwen-v5-train.ipynb`. **Đừng sửa hai thứ đó** trừ khi train lại.

### Trước / sau, trên cùng 34 hàng GOLDEN

| Chỉ số | Trước | Sau |
|---|---|---|
| `field_key` đúng chính xác | 0,0000 | **0,6970** |
| `field_key` trong từ vựng hợp đồng | 0,0000 | **0,9697** |
| `field_type` đúng | 0,8788 | **0,9697** |
| `person_role` đúng | 0,0000 | **0,4444** |
| Phát hiện chỗ trống F1 | 0,9206 | **0,9851** (recall 1,00) |
| Schema hợp lệ | 0,9706 | **1,0000** |
| Gọi cả lô kiểu production | **hỏng, 0/34** | **OK, 34/34** |
| Nhãn ngoài hợp đồng | 33 hàng | **1 hàng** |

Bằng chứng của lần chạy hỏng giữ nguyên ở [`history/before_prompt_fix_2026-08-29/`](history/before_prompt_fix_2026-08-29/).

### Còn lại gì

- `field_key` đúng 0,697 — 9 hàng sai *bên trong* từ vựng đúng (chọn nhầm key, không phải bịa key).
- `person_role` 0,444 trên **9 hàng** — mẫu quá nhỏ để kết luận.
- 1 hàng vẫn ngoài hợp đồng (`nguoi_lien_he` — key hợp lệ về hình thức nhưng không có trong registry;
  đúng theo thiết kế "ngoài taxonomy thì tự sinh snake_case tiếng Việt").
- `template_parser.py:265` gán `vai_goi_y = semantic_group`. Nhưng registry định nghĩa
  `semantic_group` là nhóm phân loại (`person_information`), còn `vai_goi_y` cần một vai trong
  `VAI_HOP_LE` (`chu_tri`, `ngay_hop`…). Hai tập này **không bao giờ giao nhau** — lỗi thiết kế
  phía pipeline, độc lập với prompt, chưa sửa.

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
