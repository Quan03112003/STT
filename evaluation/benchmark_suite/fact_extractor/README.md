# FactExtractor

Extracts decision, commitment, risk, open question and info facts from cleaned transcript
segments, with owner, due date and evidence. Golden: closed-world V2. Run:

```bash
PYTHONPATH=. .venv/bin/python evaluation/benchmark_suite/fact_extractor/scripts/run_benchmark.py \
  --golden evaluation/benchmark_suite/fact_extractor/golden/fact_extractor_golden_v2_closed_world.jsonl \
  --results evaluation/benchmark_suite/fact_extractor/results/<new_run_id>
```

Latest production run: `results/2026-09-02_production_v2/`. Status is DEVELOPMENT_ONLY:
Fact F1 0.1661, hallucination rate 0.8835 and missed-fact rate 0.7108; the Golden retains its
strict-human-only taxonomy caveat.
