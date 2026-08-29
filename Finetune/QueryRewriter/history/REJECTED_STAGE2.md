# QueryRewriter Stage-2 V1 — REJECTED

Loại khỏi deployment 2026-08-22. Giữ lại để giải thích lý do, không giữ trọng số.

| | |
|---|---|
| Model nền | `Qwen/Qwen2.5-7B-Instruct` (huấn luyện tiếp từ chính adapter Stage-1) |
| sha256 adapter | `b70d612c6504a8e3647c566f03723e74875f84ab98b87049667f198e6493873b` |
| Trạng thái artifact | **KHÔNG có trong repo này**; nằm ở workspace huấn luyện gốc |
| Bản thay thế được chọn | Stage-1 (`7c9d4fb23102ac11…`) — xem `../README.md` |

## Benchmark (Golden Retrieval V2, 61 ca, retriever production)

| | Hit@1 | Hit@3 | MRR |
|---|---|---|---|
| Stage-1 | **0,9180** | **0,9672** | **0,9432** |
| Stage-2 V1 | 0,8689 | 0,9344 | 0,9094 |

Đối đầu theo hạng của fact đúng đầu tiên: Stage-2 **thắng 2 – hoà 53 – thua 6**.

## Vì sao bị loại

Stage-2 *viết lại quá ít*. Nó giải được đại từ nhưng giữ nguyên khung hội thoại, trong khi
truy hồi cần danh từ riêng. 12/46 câu phụ thuộc ngữ cảnh bị để nguyên văn.

Nguyên nhân nằm ở **mục tiêu của dữ liệu huấn luyện**, không phải siêu tham số: prompt SFT
được viết lại thành công thức "sửa tối thiểu" để cứu tỉ lệ chấp nhận 0/9, và model học đúng
điều đó. Eval loss của nó (0,1838) thực sự tốt — nhưng nó đo mức khớp với các bản viết lại
tối thiểu, chứ không đo cái mà truy hồi thưởng.

Phân tích đầy đủ: [`../benchmarks/golden_v2/STAGE2_ARCHIVED_DO_NOT_DEPLOY.md`](../benchmarks/golden_v2/STAGE2_ARCHIVED_DO_NOT_DEPLOY.md)
và [`../benchmarks/golden_v2/GOLDEN_V2_BENCHMARK_REPORT.md`](../benchmarks/golden_v2/GOLDEN_V2_BENCHMARK_REPORT.md) §6.
