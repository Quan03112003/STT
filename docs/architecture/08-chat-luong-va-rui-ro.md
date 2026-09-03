# 08 — Chất lượng & rủi ro

> Đo bằng gì, số hiện tại, chỗ nào còn yếu.
>
> ⬅️ [07](07-trien-khai.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [09](09-mo-hinh-tu-finetune.md)

---

## 1. Các bộ đo đang có

| Thành phần | Bộ đo | Vị trí |
|---|---|---|
| Risk Assessor V2.3 | `government_benchmark_v1` — 77 đoạn, chạy đúng một lần | `Finetune/RiskAssessor/benchmarks/router_v23/` |
| QueryRewriter | Golden Retrieval V2 — 61 ca | `Finetune/QueryRewriter/benchmarks/golden_v2/` |
| TemplateParser V5 | Golden — 34 hàng | `Finetune/TemplateParser/benchmarks/golden_v1/` |
| RAG đầu-cuối | Golden V1 | `docs/evaluation/rag-benchmark-v1.md` |
| Backend | pytest — 1060 test | `tests/` |

## 2. Số hiện tại (30/08/2026)

**Risk Assessor** — gọi DeepSeek còn **81,8%** so với gọi hết, `quality_retained` = 1,00,
routed WER **bằng đúng** WER khi gọi toàn bộ.

**QueryRewriter** — Stage-1: Hit@1 0,9180 · MRR 0,9432. DeepSeek: 0,9672 · 0,9809.
Không viết lại: 0,7213 · 0,8032. → viết lại là cần thiết; DeepSeek vẫn nhỉnh hơn Stage-1.

**TemplateParser V5** — phát hiện chỗ trống F1 0,9851 (recall 1,00) · schema 1,0000 ·
`field_type` 0,9697 · **`field_key` đúng 0,6970** (23/33) · gọi cả lô 34/34.

**Backend** — 1060 passed / 2 failed. Hai lỗi đó là pgvector-trên-SQLite có sẵn, xem
[06](06-luu-tru-va-schema.md) §4.

## 3. Giới hạn của chính các bộ đo — phải nói ra

**Không bộ nào chạy trên lưu lượng production thật.**

| Bộ đo | Điểm yếu |
|---|---|
| TemplateParser Golden | n=34, **đúng 1 hàng âm** → không đo được độ đặc hiệu. 22/34 là tài liệu dựng lại. Tự khai `DEVELOPMENT_ONLY` |
| QueryRewriter Golden V2 | Gần bão hoà — DeepSeek đạt Hit@3 = 1,0 trên kho chỉ 78 fact. Một ca lệch đổi Hit@1 ~1,6 điểm |
| Risk Assessor | Chỉ họp chính phủ + FLEURS. Tỉ lệ giảm phụ thuộc mạnh vào chất lượng audio |
| `person_role` | 0,4444 trên **9 hàng** — quá nhỏ để kết luận |

## 4. Rủi ro đã biết

**Router Risk Assessor trả lời sai câu hỏi nếu dùng nhầm.** Đầu `need_curator` = *"DeepSeek
có làm giảm WER không"*, không phải *"đoạn này có lỗi không"*. Đo thật: đoạn ASR nát
`"phai tiu con mô đen"` → P = 0,012; câu sạch → P = 0,909.

**Corpus huấn luyện TemplateParser giờ đã truy được** (`Finetune/TemplateParser/datasets/train/`,
611 hàng) và **không rò rỉ** với Golden trên cả ba trục cứng (fingerprint / model_input /
filename). Trước 30/08 điều này không kiểm được.

**Prompt lúc phục vụ phải khớp prompt lúc train.** Bài học đắt: TemplateParser từng trả
`field_key` tiếng Anh và làm hỏng cả lô 34 hàng, chỉ vì prompt phục vụ khác prompt train.
`SYSTEM_PROMPT` trong `src/modal/templateparser_v5.py` **chép nguyên văn** từ notebook train,
đối chiếu khớp từng byte. **Đừng sửa** trừ khi train lại.

**Curator Qwen không phải model production.** `curator_backend = "deepseek"`. App
`p034-curator-qwen` có deploy nhưng chỉ chạy khi đổi cờ hoặc bật `CURATOR_COMPARE`.

## 5. Chốt chặn con người (HITL)

| Chốt | Ở đâu |
|---|---|
| HITL #1 — duyệt transcript | Người sửa đặt `text_cleaned_by='human'`, Curator không đụng nữa |
| HITL #2 — duyệt trường biên bản | Người dùng xem/sửa trước khi xuất |
| Critic → `needs_review` | Fact yếu bị **cấm** vào RAG |

`facts.needs_review=False` **chỉ có nghĩa** "Critic không đánh dấu yếu" — nó **không** chứng
minh đã có người duyệt. Đừng trình bày như đã qua kiểm duyệt.
