# VinaVoice Benchmark Suite

Đây là điểm vào canonical để đọc, chạy và kiểm tra benchmark của P-034/VinaVoice. Thư mục
`eval/` ở root chứa kết quả legacy; chỉ artifact được đăng ký trong `benchmark_registry.json` mới
được xem là kết quả canonical của suite này.

## Bắt đầu trong 60 giây

Chạy các lệnh từ project root, với virtualenv đã cài `requirements.txt`:

```bash
# Kiểm tra JSON/JSONL, Golden SHA256, artifact path và report anchors
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/scripts/validate_suite.py

# Chạy regression tests của evaluation infrastructure
PYTHONPATH=. .venv/bin/pytest -q tests/evaluation evaluation/benchmark_suite
```

Đọc kết quả theo thứ tự:

1. [`BENCHMARK_SUMMARY.md`](BENCHMARK_SUMMARY.md) — bảng điểm toàn dự án.
2. [`benchmark_registry.json`](benchmark_registry.json) — Golden/result/run ở dạng máy đọc được.
3. `<component>/BENCHMARK.md` — kết quả và failure quan trọng.
4. `<component>/README.md` — lệnh chạy, prerequisite và cách đọc output.

## Map thư mục

```text
benchmark_suite/
├── README.md                  # trang bắt đầu và lệnh chạy
├── BENCHMARK_SUMMARY.md       # bảng điểm mới nhất
├── benchmark_registry.json    # Golden hash, result path, run ID, backend, status
├── methodology/
│   ├── GOLDEN_DATASET_POLICY.md
│   ├── METRIC_DEFINITIONS.md
│   └── REPRODUCIBILITY.md
├── scripts/
│   └── validate_suite.py      # validator chung
├── query_rewriter/            # retrieval impact của QueryRewriter
├── template_parser/           # TemplateParser contract độc lập
├── risk_assessor/             # quyết định route sang Curator
├── curator/                   # làm sạch transcript + production guard
├── fact_extractor/            # fact/evidence/owner/due date/number
├── autofill/                  # TemplateParser → Mapper/Resolver → DOCX E2E
└── rag/                       # retrieval → answer → citation → RAGAS
```

Mỗi component dùng cùng quy ước:

```text
<component>/
├── README.md       # cách chạy và prerequisite
├── GOLDEN.md       # nguồn, provenance và trạng thái Golden
├── METHODOLOGY.md  # cách chấm và định nghĩa failure
├── BENCHMARK.md    # kết quả canonical hiện tại
├── golden/         # dataset local nếu suite quản lý trực tiếp
├── scripts/        # runner/validator riêng nếu có
└── results/        # manifest, prediction, failure và metrics theo run
```

## Các benchmark hiện có

| Component | Golden | Cách thực thi | Status/result chính |
|---|---|---|---|
| QueryRewriter | Golden Retrieval V2, 61 cases | Runner production ở `scripts/run_retrieval_eval.py`; cần DB + rewrite/retrieval backend | FINAL; MRR 0.9432 |
| TemplateParser độc lập | Contract V1, 34 rows | Artifact fine-tune đã đóng băng; runner lịch sử ở `scripts/eval_templateparser_v5_contract_v1.py` | DEVELOPMENT_ONLY; field-key 0.6970 |
| RiskAssessor | Government V1, 77 rows | Kết quả đóng băng; scorer thiếu `frozen_threshold.json` nên chưa tái chạy được | FINAL artifact; quality retained 1.0000 |
| Curator | Government V1, 77 rows | Artifact đóng băng; runner lịch sử cần candidate + DeepSeek output | SHADOW; routed-Qwen WER 0.0871 |
| FactExtractor | Closed-world V2, 30 meetings / 778 facts | Suite-local production runner | DEVELOPMENT_ONLY; F1 0.1661 |
| AutoFill | Human Golden V1, 30 records / 204 fields | Suite-local deterministic hoặc full-production runner | FINAL; E2E macro-F1 0.7575 |
| RAG / RAGAS | 35 Human Golden | Production runner, append-only checkpoint/resume | Generation/citation FINAL; RAGAS BLOCKED |

## Lệnh chạy theo component

### FactExtractor

Đọc [`fact_extractor/README.md`](fact_extractor/README.md). Kiểm tra Golden rồi tạo một run mới:

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/fact_extractor/scripts/validate_golden.py \
  evaluation/benchmark_suite/fact_extractor/golden/fact_extractor_golden_v2_closed_world.jsonl

PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/fact_extractor/scripts/run_benchmark.py \
  --golden evaluation/benchmark_suite/fact_extractor/golden/fact_extractor_golden_v2_closed_world.jsonl \
  --results evaluation/benchmark_suite/fact_extractor/results/<new_run_id>
```

Đây là online production benchmark: cần production LLM trong `.env` và có chi phí API.

### AutoFill

Đọc [`autofill/README.md`](autofill/README.md). `--deterministic-only` chỉ dùng cho smoke/resolver;
bỏ flag này để chạy TemplateParser, FieldMapper và DOCX E2E production:

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/autofill/scripts/validate_golden.py \
  evaluation/benchmark_suite/autofill/golden/minutes_autofill_golden_human_v1.jsonl \
  evaluation/benchmark_suite/autofill/golden

PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/autofill/scripts/run_benchmark.py \
  --golden evaluation/benchmark_suite/autofill/golden/minutes_autofill_golden_human_v1.jsonl \
  --package-root evaluation/benchmark_suite/autofill/golden \
  --results evaluation/benchmark_suite/autofill/results/<new_run_id>
```

Full-production mode cần TemplateParser/FieldMapper backend và có thể phát sinh chi phí API.

### RAG, citation và RAGAS

Đọc [`rag/README.md`](rag/README.md). Chạy generation/retrieval/citation trong thư mục mới;
RAGAS mặc định tắt:

```bash
PYTHONPATH=. .venv/bin/python scripts/run_rag_benchmark.py \
  --gold evaluation/benchmark_suite/rag/golden/rag_golden_human_v1.jsonl \
  --results evaluation/benchmark_suite/rag/results/<new_run_id>/results.jsonl \
  --manifest evaluation/benchmark_suite/rag/results/<new_run_id>/run_manifest.json \
  --report evaluation/benchmark_suite/rag/results/<new_run_id>/report.json \
  --events evaluation/benchmark_suite/rag/results/<new_run_id>/run_events.jsonl \
  --variants production_rewriter
```

Thêm `--enable-ragas` chỉ khi được phép gửi input tới Gemini và chấp nhận chi phí. Runner đọc
`GEMINI_API_KEY_1`, `GEMINI_API_KEY_2`, ... rồi fallback sang `GEMINI_API_KEY` và
`GOOGLE_API_KEY`; không ghi secret ra artifact. Checkpoint RAGAS là `(case_id, variant, metric)`.

Resume canonical run hiện tại phải giữ nguyên model, Golden, corpus, metric config và path:

```bash
EVALUATION_GEMINI_MODEL=gemini-3.6-flash EVALUATION_GEMINI_MAX_TOKENS=8192 \
PYTHONPATH=. .venv/bin/python scripts/run_rag_benchmark.py \
  --gold evaluation/benchmark_suite/rag/golden/rag_golden_human_v1.jsonl \
  --results evaluation/benchmark_suite/rag/results/2026-09-02_production_v4/results.jsonl \
  --manifest evaluation/benchmark_suite/rag/results/2026-09-02_production_v4/run_manifest.json \
  --report evaluation/benchmark_suite/rag/results/2026-09-02_production_v4/report.json \
  --events evaluation/benchmark_suite/rag/results/2026-09-02_production_v4/run_events.jsonl \
  --ragas-checkpoints evaluation/benchmark_suite/rag/results/2026-09-02_production_v4/ragas_checkpoints.jsonl \
  --variants production_rewriter --enable-ragas --resume
```

Run ID phải tiếp tục là `b42ea704bc5d9a256ec4`. Nếu judge model/config thay đổi, tạo run mới;
không trộn score vào v4. Khi probe/metric bị `NETWORK_TIMEOUT`, không rotate key.

### QueryRewriter, TemplateParser độc lập, RiskAssessor và Curator

Bốn component này là benchmark artifact đóng băng/import từ `Finetune/`, chưa có suite-local runner
thống nhất. Điểm vào và giới hạn cụ thể:

- [`query_rewriter/README.md`](query_rewriter/README.md)
- [`template_parser/README.md`](template_parser/README.md)
- [`risk_assessor/README.md`](risk_assessor/README.md)
- [`curator/README.md`](curator/README.md)

Riêng RiskAssessor đang bị block tái chạy vì thiếu artifact `frozen_threshold.json`; không dựng lại
threshold từ Golden benchmark chỉ để làm cho runner chạy được.

Không chạy lại artifact đã dùng để chọn model như một “unseen test”. Run mới phải dùng output mới và
ghi lại Git commit, backend, Golden SHA256 cùng model version.

## Coverage của meeting-agent graph

```text
Curator             → benchmark_suite/curator/             CÓ
RiskAssessor/router → benchmark_suite/risk_assessor/       CÓ
Analyst             →                                      THIẾU canonical benchmark
FactExtractor       → benchmark_suite/fact_extractor/      CÓ
Critic              → scripts/run_critic_eval.py           runner rời, chưa vào registry
Highlighter         →                                      THIẾU canonical benchmark
TemplateParser      → benchmark_suite/template_parser/     CÓ standalone
FieldMapper         → benchmark_suite/autofill/            CÓ trong AutoFill/E2E
RAG Answer          → benchmark_suite/rag/                 CÓ qua generation/citation/RAGAS
```

Không diễn giải mock output của Analyst/Highlighter hoặc `eval/results/critic_predictions.json` là
benchmark canonical cho đến khi có Golden, methodology, registry entry và report tương ứng.

## Quy tắc output và an toàn

- Không ghi đè Golden hoặc canonical result khi thử nghiệm.
- Mỗi run mới dùng thư mục mới; chỉ resume khi manifest khớp hoàn toàn.
- Giữ prediction/failure, không chỉ giữ aggregate metrics.
- Không commit `.env`, API key hoặc authorization header.
- Quota judge là `RESUMABLE_EXTERNAL_QUOTA_BLOCKER`, không phải model failure.
- Chạy `validate_suite.py` sau khi cập nhật Golden, result, report hoặc registry.
