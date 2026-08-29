# QueryRewriter Stage-1 — bằng chứng Golden Retrieval V2

Chuyển từ repo `FineTune-QueryRewriter` sang P-034 ngày 2026-08-29, kèm adapter và
app Modal, để mọi thứ cần cho việc phục vụ model nằm cùng một chỗ với code gọi nó.

## Kết luận đã chốt (2026-08-22, chủ dự án)

```
QueryRewriter tự host  =  Stage-1 adapter  (sha256 7c9d4fb2…)   ĐANG DEPLOY
Stage-2 V1             =  TỪ CHỐI deploy, chỉ giữ để phân tích
Đường production       =  VẪN LÀ DeepSeek
```

Deploy app Modal **không phải** là cắt chuyển production. Nó chỉ làm cho lựa chọn tự host
dùng được. Cờ `query_rewriter_backend` vẫn để `deepseek`; đổi sang `modal` là một quyết
định riêng — xem `DEPLOYMENT_DECISION.md` §"Scope of this decision".

## Số liệu Golden V2 (61 case người gán nhãn, cùng một retriever production)

| hệ thống | Hit@1 | Hit@3 | MRR |
|---|---|---|---|
| Không viết lại | 0.7213 | 0.8525 | 0.8032 |
| DeepSeek (production) | **0.9672** | **1.0000** | **0.9809** |
| Stage-1 (tự host) | 0.9180 | 0.9672 | 0.9432 |
| Stage-2 V1 | 0.8689 | 0.9344 | 0.9094 |

DeepSeek vẫn nhỉnh hơn Stage-1. Đó là lý do production không đổi.

**Giới hạn của bằng chứng, phải đọc kèm**: benchmark gần bão hoà — DeepSeek đạt
Hit@3 = 1.0000 trên kho 78 fact, một case lệch làm Hit@1 đổi ~1,6 điểm, và cả bốn hệ
thống giải đúng toàn bộ 15/15 case đã độc lập. Việc **loại Stage-2** có cơ sở vững (thua
mọi chỉ số và thua đối đầu 2-53-6), nhưng so sánh "Stage-1 với DeepSeek" dựa trên biên
rất mỏng.

## Vì sao Stage-2 bị loại

Nó được huấn luyện theo mục tiêu **sửa tối thiểu** — một bản vá prompt để cứu tỉ lệ chấp
nhận 0/9 — và model học đúng điều đó. Nhưng retrieval cần danh từ riêng, không cần câu
được giữ nguyên khung hội thoại: 12 trong 46 câu phụ thuộc ngữ cảnh bị để nguyên,
+2,1 từ trung bình so với +5,7 của Stage-1. Eval loss của nó (0.1838) thật sự tốt — nó đo
độ khớp với các bản sửa tối thiểu, mà đó không phải thứ retrieval thưởng.

## File trong thư mục này

| file | nội dung |
|---|---|
| `GOLDEN_V2_BENCHMARK_REPORT.md` | Báo cáo đầy đủ, gồm §6 phân tích Stage-2 |
| `DEPLOYMENT_DECISION.md` | Quyết định chọn adapter + ràng buộc mang theo |
| `STAGE2_ARCHIVED_DO_NOT_DEPLOY.md` | Vì sao Stage-2 không được phục vụ |
| `benchmark_metrics.json` | Số liệu thô của bảng trên |
| `golden_retrieval_manifest.json` | Manifest bộ Golden V2 (FROZEN, 61 case, 37 case bị loại kèm lý do) |

## Thứ KHÔNG nằm trong git

| đường dẫn | vì sao |
|---|---|
| `data/evaluation/golden_retrieval.jsonl` | Chứa UUID và nội dung nội bộ; `data/` bị gitignore (`.gitignore:40`) |
| `data/evaluation/golden_v2_benchmark_predictions.jsonl` | Như trên |
| `Finetune/query_rewriter_finetune/stage1_adapter/adapter/adapter_model.safetensors` | 38,5 MB; `*.safetensors` bị gitignore (`.gitignore:43`), giống mọi adapter khác trong repo |

Ba file này nằm trên đĩa và **bắt buộc phải có** thì `modal deploy` mới chạy được
(`add_local_dir` đọc thẳng từ đĩa). Máy mới phải chép lại từ nguồn gốc.

## Ràng buộc mang theo

* Stage-1 adapter và `configs/LOCKED.json` **đóng băng** — không train thêm, không đổi config.
  Container tự kiểm sha256 lúc khởi động và **từ chối phục vụ** nếu lệch: phục vụ âm thầm
  một adapter khác là làm vô hiệu mọi con số trong benchmark đã dùng để chọn nó.
* Golden V2 **đã đóng băng và đã bị dùng**. Nếu làm Stage-2 V2 thì cần **bộ đánh giá mới,
  chưa từng thấy** — V2 không còn là held-out trung thực cho model tinh chỉnh theo nó.
* Stage-2 V2 **không** đang được làm.
