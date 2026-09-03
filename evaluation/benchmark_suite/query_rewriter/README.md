# QueryRewriter

Rewrites follow-up questions into retrieval-ready standalone queries. Input is a message plus up to
three history turns; output is one query. Golden: 61 human-labelled relevant-Fact cases. Current
status: FINAL validation benchmark, already consumed for model selection. Latest MRR: 0.9432.

Chạy lại benchmark (cần database và production LLM backend đã được cấu hình):

```bash
PYTHONPATH=. .venv/bin/python scripts/run_retrieval_eval.py \
  --gold Finetune/QueryRewriter/benchmarks/stage1_v1/queryrewriter_benchmark_v1.jsonl \
  --output evaluation/benchmark_suite/query_rewriter/results/<new_run_id>
```

Luôn dùng một thư mục `<new_run_id>` mới; không ghi đè metrics đã công bố. Golden này đã được dùng
cho model selection nên kết quả chỉ còn giá trị validation, không phải blind test.

Canonical source report: `Finetune/QueryRewriter/benchmarks/stage1_v1/REPORT.md`.
