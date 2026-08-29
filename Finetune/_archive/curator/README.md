# Curator Qwen — SHADOW_ONLY (không phải model production)

Production Curator dùng **DeepSeek**: `src/config.py` đặt `curator_backend = "deepseek"` và
`.env` không ghi đè. Qwen Curator chỉ chạy khi có người đổi `CURATOR_BACKEND=qwen` hoặc bật
`CURATOR_COMPARE=true` để đối chiếu.

## Giữ lại cái gì, vì sao

| Đường dẫn | Vì sao giữ |
|---|---|
| `model/curator_stage1_it85_checkpoint22/` | Adapter **đang nằm trên Modal Volume** `p034-curator-models`. Xoá là app `p034-curator-qwen` không dựng lại được. sha256 `808ac7fc0fb3d786…`. Thư mục để chế độ chỉ-đọc, đúng như bản gốc. |
| `rollback/curator_stage1_full_adapter/` | Bản cũ, `scripts/upload_curator_qwen_modal.py` ghi rõ đây là đường lui. sha256 `27efca4d6a41246f…` |
| `eval/curator_stage1_it85_eval/` | Kết quả đánh giá IT85 — bằng chứng vì sao checkpoint-22 được chọn |
| `runs/` | Chỉ số + báo cáo của các lần train bị loại (government v1/v2, LR probe 1e-4 / 3e-5, stage1 final/repair). **Đã bỏ trọng số**, chỉ còn JSON/MD/TXT. |
| `tooling/` | Script và notebook train/đánh giá Curator |
| `kaggle_kernels/` | Kernel Kaggle của từng lần chạy — logic duy nhất, không có bản sao |
| `repair_v1/{glossary.txt,tech_terms.txt}` | Từ điển thuật ngữ, file duy nhất trong gói repair_v1 |

## Đã xoá cái gì

Tất cả đều đã chứng minh trùng byte hoặc dựng lại được:

- `Finetune/curator_finetune/runs/**` (584 MB) — checkpoint của các lần train bị loại. Adapter
  `808ac7fc…` có **11 bản sao trùng byte** trong repo; giữ đúng một bản ở `model/`.
- `kaggle_smoke/deps/` (237 MB) — 3 bánh xe `bitsandbytes`, tải lại từ PyPI.
- `kaggle_repair_v1/{dataset,upload_minimal}`, `kaggle_it85*/`, `kaggle_government_*`,
  `kaggle_curator_router_*` — thư mục **vận chuyển** lên Kaggle. Đã kiểm từng file bằng
  sha256: 0 file duy nhất, trừ những file đã chuyển vào đây.
- `Finetune/kaggle_curator_government_v{1,2}_{input,upload}` (160 MB) — 27 file mỗi thư mục,
  **0 file duy nhất**.
- `Curator-Final/` ở gốc repo (39 MB) — trùng hoàn toàn với `runs/curator_stage1_it85_repair_v1`.
- `curator_finetune/` ở gốc repo — 2 manifest duy nhất đã gộp vào `Finetune/_shared/corpus/public_v1/manifests/`.
- Bản chép `tokenizer.json` (11,4 MB/bản) trong các thư mục adapter đã lưu — tải lại từ Hugging Face
  theo `adapter_config.json`.
- Bãi dự đoán `*_outputs.jsonl` và `deepseek_cache.jsonl` trong `runs/`.

## Dữ liệu huấn luyện

Nằm ở `Finetune/_shared/corpus/` (gitignore): `curator_train_v1`, `curator_train_v2_it85`,
`curator_government_v{1,2}_train`, `curator_workshop_filtered_v1`, `workshop_*`, `audit_v*`,
cùng kho audio `government_v1/` và `public_v1/`. Kho này dùng chung với Risk Assessor.
