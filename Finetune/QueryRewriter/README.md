# QueryRewriter Stage-1 — ACTIVE

Viết lại câu hỏi phụ thuộc ngữ cảnh thành câu độc lập trước khi truy hồi fact.
*"Còn cách tính phí thì sao?"* → *"Cách tính phí của sản phẩm vay tín chấp của Ngân hàng ACB như thế nào?"*

| | |
|---|---|
| **Model nền** | `Qwen/Qwen2.5-7B-Instruct` |
| **Bản được chọn** | `stage1_general_viwiki`, đóng băng 2026-08-21 |
| **Cách finetune** | LoRA r=16 α=32 dropout=0.05 trên q/k/v/o_proj · fp16 · completion-only loss · 1 epoch / 20.000 ví dụ · Tesla T4 |
| **Artifact** | [`model/adapter_model.safetensors`](model/adapter_model.safetensors) — sha256 `7c9d4fb23102ac11…` |
| **Config đóng băng** | [`configs/LOCKED.json`](configs/LOCKED.json) · [`configs/MODEL_LOCK.json`](configs/MODEL_LOCK.json) |
| **Hợp đồng prompt** | [`common.py`](common.py) — Modal nạp đúng file này, đừng sửa rời |
| **Golden Dataset** | `data/evaluation/golden_retrieval.jsonl` (61 ca) — gitignore, xem [`benchmarks/golden_v2/README.md`](benchmarks/golden_v2/README.md) |
| **Benchmark cuối** | [`benchmarks/golden_v2/`](benchmarks/golden_v2/) |
| **Deploy** | Modal `concainit452005` / env `main` · app `p034-query-rewriter` · class `QueryRewriter` · T4 |
| **Gọi từ production** | `src/services/modal_query_rewriter.py`, bật bằng `QUERY_REWRITER_BACKEND=modal` |

## Chỉ số đã chọn ra bản này

Trên Golden V2 (61 ca, kho 78 fact, retriever không đổi):

| Hệ | Hit@1 | Hit@3 | MRR | Độ trễ viết lại (p50) |
|---|---|---|---|---|
| Không viết lại | 0,7213 | 0,8525 | 0,8032 | — |
| **Stage-1 (bản này)** | **0,9180** | 0,9672 | **0,9432** | ~1,3 s (ấm) |
| DeepSeek | 0,9672 | 1,0000 | 0,9809 | ~1,0 s |

Viết lại là cần thiết — nó nâng Hit@1 từ 0,72 lên 0,92. Nhưng **DeepSeek vẫn nhỉnh hơn Stage-1**.
Stage-1 tồn tại như lựa chọn tự host, không phải bản thắng benchmark. Quyết định đầy đủ:
[`benchmarks/golden_v2/DEPLOYMENT_DECISION.md`](benchmarks/golden_v2/DEPLOYMENT_DECISION.md).

⚠️ Benchmark gần bão hoà (DeepSeek đạt Hit@3 = 1,0 trên kho chỉ 78 fact; một ca lệch làm Hit@1
đổi ~1,6 điểm). Việc **loại Stage-2** có cơ sở vững; so sánh **Stage-1 vs DeepSeek** thì dựa trên
biên rất mỏng — muốn cắt chuyển production thì đo lại trên bộ chưa dùng.

## Bản bị loại

- **Stage-2 V1** — [`history/REJECTED_STAGE2.md`](history/REJECTED_STAGE2.md). Thua Stage-1 mọi chỉ số,
  thua đối đầu 2-53-6. Adapter KHÔNG nằm trong repo này.

## Dựng lại

```bash
modal profile activate concainit452005
modal deploy deploy/modal_query_rewriter.py
```

Trọng số **nung thẳng vào image** từ `Finetune/QueryRewriter/model/` (`add_local_dir`), không qua
Modal Volume. Nghĩa là `adapter_model.safetensors` phải có mặt trên đĩa thì deploy mới chạy —
mà file đó bị `.gitignore` (`*.safetensors`). Máy mới phải chép tay, xem
[`benchmarks/golden_v2/README.md`](benchmarks/golden_v2/README.md).

## File nào là nguồn sự thật

| Câu hỏi | File |
|---|---|
| Trọng số nào đang chạy? | `configs/LOCKED.json` → sha256; container tự đối chiếu lúc khởi động |
| Prompt nào? | `common.py` |
| Vì sao chọn bản này? | `benchmarks/golden_v2/DEPLOYMENT_DECISION.md` |
| Số liệu? | `benchmarks/golden_v2/benchmark_metrics.json` |
