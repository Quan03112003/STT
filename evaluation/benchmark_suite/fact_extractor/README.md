# FactExtractor

Extracts decision, commitment, risk, open question and info facts from cleaned transcript
segments, with owner, due date and evidence. Golden: closed-world V2.

Kiểm tra Golden và manifest trước khi gọi production LLM:

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/fact_extractor/scripts/validate_golden.py \
  evaluation/benchmark_suite/fact_extractor/golden/fact_extractor_golden_v2_closed_world.jsonl
```

Chạy benchmark:

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/fact_extractor/scripts/run_benchmark.py \
  --golden evaluation/benchmark_suite/fact_extractor/golden/fact_extractor_golden_v2_closed_world.jsonl \
  --results evaluation/benchmark_suite/fact_extractor/results/<new_run_id>
```

Lệnh chạy dùng production FactExtractor/LLM backend, cần cấu hình môi trường hợp lệ và phát sinh API
cost. Luôn dùng `<new_run_id>` mới để giữ nguyên artifact của các lần chạy trước.

Latest production run: `results/2026-09-02_production_v2/`. Status is DEVELOPMENT_ONLY:
Fact F1 0.1661, hallucination rate 0.8835 and missed-fact rate 0.7108; the Golden retains its
strict-human-only taxonomy caveat.
