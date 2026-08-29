# P-034 — Model Registry

Nguồn sự thật vận hành cho các model Qwen tự finetune. **Ba model đang chạy production**,
chứng minh từ `.env` thật + code runtime, không phải từ tên thư mục.

```
Finetune/
├── QueryRewriter/    ACTIVE   viết lại câu hỏi trước khi truy hồi fact
├── TemplateParser/   ACTIVE   đọc mẫu Word, tìm chỗ trống + đặt tên trường
├── RiskAssessor/     ACTIVE   chấm P(Need-Curator), quyết định gọi DeepSeek hay không
├── _shared/corpus/   dữ liệu thô dùng chung (~1,8 GB, gitignore)
└── _archive/curator/ Curator Qwen — KHÔNG chạy production
```

Mỗi thư mục model có cùng bộ: `model/` · `configs/` · `datasets/` · `benchmarks/` ·
`history/` · `README.md` · `configs/MODEL_LOCK.json`.

---

## 1. QueryRewriter Stage-1

| Trường | Giá trị |
|---|---|
| Vai trò | Viết lại câu hỏi phụ thuộc ngữ cảnh thành câu độc lập trước khi truy hồi fact |
| Trạng thái | **ACTIVE** |
| Model nền | `Qwen/Qwen2.5-7B-Instruct` |
| Cách finetune | LoRA r=16 α=32, q/k/v/o_proj, fp16, completion-only, 1 epoch / 20.000 ví dụ |
| Bản được chọn | `stage1_general_viwiki`, LOCKED 2026-08-21 |
| Artifact | `QueryRewriter/model/adapter_model.safetensors` |
| SHA256 | `7c9d4fb23102ac11c9a9369aa01a37074a4c340a72f9177c820a19c9e697bde0` |
| Train dataset | ViWiki 20.000 cặp (sha256 nguồn trong `configs/LOCKED.json`) |
| Golden dataset | `data/evaluation/golden_retrieval.jsonl` — 61 ca (gitignore) |
| Eval dataset | như trên; manifest `benchmarks/golden_v2/golden_retrieval_manifest.json` |
| Benchmark cuối | `QueryRewriter/benchmarks/golden_v2/` |
| Chỉ số chính | Hit@1 0,9180 · Hit@3 0,9672 · MRR 0,9432 (DeepSeek: 0,9672 / 1,0000 / 0,9809) |
| Config đóng băng | `QueryRewriter/configs/LOCKED.json` |
| Gọi từ production | `src/services/modal_query_rewriter.py`, cờ `QUERY_REWRITER_BACKEND=modal` |
| Modal app / class | `p034-query-rewriter` / `QueryRewriter` (T4) |
| Nơi để trọng số | Nung vào image lúc deploy (`add_local_dir`) — **không** dùng Volume |
| Dựng lại | `modal deploy deploy/modal_query_rewriter.py` |
| Vì sao chọn | Bản duy nhất được duyệt cho tự host; nâng Hit@1 từ 0,72 (không viết lại) lên 0,92 |
| Bản bị loại | Stage-2 V1 → `QueryRewriter/history/REJECTED_STAGE2.md` |

---

## 2. TemplateParser Qwen V5

| Trường | Giá trị |
|---|---|
| Vai trò | Đọc mẫu biên bản Word: ô nào là chỗ trống, thuộc trường nào |
| Trạng thái | **ACTIVE** (kèm khiếm khuyết đã ghi nhận — xem README) |
| Model nền | `Qwen/Qwen3-4B-Instruct-2507` |
| Cách finetune | LoRA, 1 epoch, batch 1 × accum 8, lr 2e-5, seed 42 |
| Bản được chọn | `checkpoint-77` (chọn trên DEV) |
| Artifact | `TemplateParser/model/adapter_model.safetensors` |
| SHA256 | `d18ebf311f6b7f25fb0cbef40bba85dbdfef11318dedd30a8c1fbc7acb728c4f` |
| Train dataset | **Không xác định được** — corpus huấn luyện checkpoint-77 không có ở repo nào |
| Golden dataset | `TemplateParser/benchmarks/golden_v1/templateparser_benchmark_v1.jsonl` (34 hàng) |
| Eval dataset | như trên (`DEVELOPMENT_ONLY`) |
| Benchmark cuối | `TemplateParser/benchmarks/golden_v1/templateparser_result.json` |
| Chỉ số chính | schema hợp lệ 0,971 · phát hiện chỗ trống F1 0,921 · **field_key đúng 0,0000** · gọi cả lô THẤT BẠI |
| Ngưỡng | Không áp dụng (`benchmarks/golden_v1/frozen_threshold.json`) |
| Hợp đồng nhãn | `TemplateParser/benchmarks/golden_v1/label_contract.json` |
| Gọi từ production | `src/services/modal_templateparser_v5.py`, cờ `TEMPLATE_PARSER_BACKEND=qwen_v5` |
| Modal app / class | `p034-templateparser-v5` / `TemplateParserV5` (T4) |
| Nơi để trọng số | Modal Volume `p034-templateparser-models:/templateparser_v5` |
| Dựng lại | `scripts/upload_templateparser_v5_modal.py` rồi `modal deploy src/modal/templateparser_v5.py` |
| Vì sao chọn | Chọn trên DEV trước khi chạy Golden; `production_status: CANARY` |
| Bản bị loại | `TemplateParser/history/superseded_2026-08-29_run1/` (lần đánh giá cũ, không phải model khác) |

---

## 3. Risk Assessor V2.3

| Trường | Giá trị |
|---|---|
| Vai trò | Chấm P(Need-Curator) cho từng đoạn STT; `>= 0,29` mới gọi DeepSeek Curator |
| Trạng thái | **ACTIVE** |
| Model nền | `Qwen/Qwen2.5-3B-Instruct` |
| Cách finetune | QLoRA 4-bit, r=16, max_len=384, 3 epoch, 6 đầu đa nhiệm (đầu sản xuất: `need_curator`) |
| Bản được chọn | `risk_assessor_v2_3` |
| Artifact | `RiskAssessor/model/{lora/, heads.pt, tokenizer/}` |
| SHA256 | lora `039182071b7373a2d7abb133c6ffea533bf2d10c841aa83691003a13bb2b43d3` · heads `fc184deeecdffdaf2d6ceb341ef1aeeee16c9756863fa6fca9123bc2532ba69c` |
| Train dataset | `_shared/corpus/risk_assessor_v2_3/train.jsonl` — 9.544 bản ghi (gitignore) |
| Golden dataset | `RiskAssessor/datasets/eval/government_benchmark_v1.jsonl` — 77 đoạn, chạy đúng một lần |
| Eval dataset | như trên + `datasets/eval/gov_benchmark_77.jsonl` |
| Benchmark cuối | `RiskAssessor/benchmarks/router_v23/` |
| Chỉ số chính | govbench: routed WER 0,0710 = DeepSeek toàn bộ · `quality_retained` 1,00 · giảm gọi 18,2 % · 0 tụt hạng nghiêm trọng |
| Ngưỡng đóng băng | **0,29** — `RiskAssessor/configs/frozen_threshold.json` (artifact, không hardcode) |
| Gọi từ production | `src/services/risk_assessor_router.py` → `modal_risk_assessor.py`, cờ `CURATOR_RISK_ROUTER_ENABLED` |
| Modal app / class | `p034-risk-assessor-v23` / `RiskAssessorV23` (**L4**) |
| Nơi để trọng số | Modal Volume `p034-risk-assessor-models:/risk_assessor_v23` |
| Dựng lại | `scripts/upload_risk_assessor_v23_modal.py` rồi `modal deploy src/modal/risk_assessor_v23.py` |
| Vì sao chọn | Quét ngưỡng chọn `call_rate` thấp nhất còn giữ `quality_retained >= 0,95` trên n=281 |
| Bản bị loại | v1 / v2 / v2_1 / v2_2 — dữ liệu còn ở `_shared/corpus/risk_assessor_v*` |

---

## Curator Qwen — KHÔNG ACTIVE

| | |
|---|---|
| Trạng thái | **SHADOW_ONLY** |
| Provider production | **DeepSeek** — `curator_backend = "deepseek"`, `.env` không ghi đè |
| Adapter được chọn | `_archive/curator/model/curator_stage1_it85_checkpoint22` (sha256 `808ac7fc0fb3d786…`) |
| Bản rollback | `_archive/curator/rollback/curator_stage1_full_adapter` (sha256 `27efca4d6a41246f…`) |
| Modal app | `p034-curator-qwen` / `CuratorQwen` — **đã deploy nhưng chỉ dùng khi `CURATOR_BACKEND=qwen` hoặc `CURATOR_COMPARE=true`** |
| Bằng chứng giữ lại | `_archive/curator/{eval,runs,tooling,kaggle_kernels}` |

Adapter được giữ vì app Modal đang tồn tại và chỉ dựng lại được từ chính file này. Mọi
checkpoint train khác, gói vận chuyển Kaggle và bản sao trùng byte đã xoá — xem
`_archive/curator/README.md`.

---

## Ba model này chạy ở đâu

Tất cả trên **một** workspace Modal: `concainit452005`, environment `main`.

```bash
modal profile activate concainit452005
modal app list --env main
```

Trước 2026-08-29 mỗi app nằm một workspace riêng (`thangg05`, `chirio2tien`, `hung-ai-labs`).
Đã gom về một mối để deploy và CI/CD chỉ cần đúng một token.

### CI/CD

`.github/workflows/` **không deploy Modal** — cả ba workflow (`ci.yml`, `deploy-render.yml`,
`deploy-vps.yml`) chỉ dựng image và đẩy sang Render/VPS. Deploy Modal vẫn là thao tác tay:

```bash
modal profile activate concainit452005
modal deploy deploy/modal_query_rewriter.py
modal deploy src/modal/templateparser_v5.py
modal deploy src/modal/risk_assessor_v23.py
.venv/bin/python scripts/smoke_modal_all.py --profile concainit452005
```

Cái mà CI/CD **có** đụng tới là *runtime*: backend chạy trên Render/VPS gọi sang Modal bằng
`MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` + `MODAL_ENVIRONMENT=main` lấy từ `.env` của server
(xem `.env.example`). Hai biến đó **phải thuộc workspace `concainit452005`** — nếu là token
workspace khác thì `Cls.from_name` báo "không tìm thấy app", nghe như app chưa deploy chứ
không nghe như sai xác thực.
