# AutoFill

Benchmarks TemplateParser, FieldMapper, deterministic MinutesFieldResolver and DOCX end-to-end
filling against the same frozen 30-record embedded snapshot. Run the currently authorized local
layer with:

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/autofill/scripts/run_benchmark.py \
  --golden evaluation/benchmark_suite/autofill/golden/minutes_autofill_golden_human_v1.jsonl \
  --package-root evaluation/benchmark_suite/autofill/golden \
  --results evaluation/benchmark_suite/autofill/results/<new_run_id> --deterministic-only
```

Status: PARTIAL deterministic. Latest resolver wrong-auto-fill rate: 0.4800.

