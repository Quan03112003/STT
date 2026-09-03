# AutoFill

Benchmarks TemplateParser, FieldMapper, deterministic MinutesFieldResolver and DOCX end-to-end
filling against the same frozen 30-record embedded snapshot.

Kiểm tra package Golden:

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/autofill/scripts/validate_golden.py \
  evaluation/benchmark_suite/autofill/golden/minutes_autofill_golden_human_v1.jsonl \
  evaluation/benchmark_suite/autofill/golden
```

Chạy đầy đủ production benchmark (TemplateParser, FieldMapper, resolver và E2E DOCX):

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/autofill/scripts/run_benchmark.py \
  --golden evaluation/benchmark_suite/autofill/golden/minutes_autofill_golden_human_v1.jsonl \
  --package-root evaluation/benchmark_suite/autofill/golden \
  --results evaluation/benchmark_suite/autofill/results/<new_run_id>
```

Production layers require the configured external backend and can incur API cost. Use
`--deterministic-only` only for a local resolver smoke test; it is not the full benchmark.

Latest canonical run: `results/2026-09-02_production_v3/`. Status: FINAL. Inspect its manifest,
per-case predictions and metrics together; do not copy only one aggregate number out of context.
