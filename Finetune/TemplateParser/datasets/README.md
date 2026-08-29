# TemplateParser — datasets

| Vai trò | Đường dẫn thật |
|---|---|
| **GOLDEN / benchmark input** | [`../benchmarks/golden_v1/templateparser_benchmark_v1.jsonl`](../benchmarks/golden_v1/templateparser_benchmark_v1.jsonl) — 34 hàng |
| Hợp đồng nhãn | [`../benchmarks/golden_v1/label_contract.json`](../benchmarks/golden_v1/label_contract.json) |
| TRAIN / DEV | **Không tồn tại trong repo.** |

Golden nằm cạnh kết quả trong `benchmarks/golden_v1/` để cả gói đánh giá (input → dự đoán →
lỗi → báo cáo) đọc được thành một mạch, đúng như lúc nó được sinh ra.

Về TRAIN: corpus thật sự huấn luyện `checkpoint-77` **không xác định được** — 77 bước × accum 8
≈ 610 ví dụ, trong khi bộ V5 nằm cạnh Golden chỉ có 367 hàng TRAIN và `QWEN_V5_DATA_LOCK.json`
ghi `training_launched=false`. Xem `../README.md` mục CẢNH BÁO.
