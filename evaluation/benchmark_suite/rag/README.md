# RAG / RAGAS

Evaluates retrieval variants, answer generation, stable Fact/evidence citations and optional RAGAS.
The canonical runner is `scripts/run_rag_benchmark.py`; paid RAGAS is off unless
`--enable-ragas` is explicit.

Tạo một run mới:

```bash
PYTHONPATH=. .venv/bin/python scripts/run_rag_benchmark.py \
  --gold evaluation/benchmark_suite/rag/golden/rag_golden_human_v1.jsonl \
  --results evaluation/benchmark_suite/rag/results/<new_run_id>/results.jsonl \
  --manifest evaluation/benchmark_suite/rag/results/<new_run_id>/run_manifest.json \
  --report evaluation/benchmark_suite/rag/results/<new_run_id>/report.json \
  --events evaluation/benchmark_suite/rag/results/<new_run_id>/run_events.jsonl \
  --variants production_rewriter
```

Chỉ thêm `--enable-ragas` khi Gemini judge đã được cấu hình và người chạy chấp nhận API cost.
Production generation/citation đã hoàn tất cho 35 Human Golden cases trong canonical v4; các answer
đã lưu phải được tái sử dụng khi resume, không generate lại.

RAGAS của run hiện tại vẫn là `RESUMABLE_EXTERNAL_QUOTA_BLOCKER`. Health probe gần nhất gặp
`NETWORK_TIMEOUT`, vì vậy không xoay key do timeout và chưa resume judge. Lệnh resume chính xác,
quy tắc checkpoint/key rotation và run ID hiện tại nằm ở [README của suite](../README.md). Results
được lập chỉ mục trong [`BENCHMARK.md`](BENCHMARK.md).
