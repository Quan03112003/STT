# Finetune/_shared

Dữ liệu thô dùng chung giữa Risk Assessor (đang chạy) và Curator Qwen (shadow).

`corpus/` — ~1,8 GB, **gitignore** (`.gitignore` → `/Finetune/_shared/corpus/`). Đây là nguồn
để dựng lại benchmark, không phải thứ cần phiên bản hoá trong Git.

| Thư mục | Nội dung |
|---|---|
| `government_v1/` (1,0 GB) | Audio phiên họp Quốc hội + nhãn vàng — nguồn của `government_benchmark_v1` |
| `public_v1/` (630 MB) | FLEURS tiếng Việt, đoạn đã chọn + manifest |
| `risk_assessor_v2_3/` | TRAIN/DEV thật sự huấn luyện model đang chạy |
| `risk_assessor_v{1,2,2_1,2_2}/` | Các đời nhãn trước đó — lịch sử, không dùng để train bản hiện tại |
| `workshop_*`, `audit_v*` | Nhãn từ workshop + kết quả kiểm nhãn |
| `curator_*` | Dữ liệu train Curator (không phải model production) |

Trước 2026-08-29 thư mục này tên là `Finetune/curator_finetune/data/`. Đổi tên vì nó phục vụ
Risk Assessor nhiều hơn Curator, và Curator thì không chạy production.
