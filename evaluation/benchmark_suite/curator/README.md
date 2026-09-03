# Curator

Cleans ASR transcript while preserving segment structure. The verified Government-domain router
benchmark rejects the self-hosted checkpoint for promotion. Status: SHADOW / NOT PROMOTION READY.
Original report: `Finetune/_archive/curator/runs/curator_router_benchmark_v1/benchmark_report.md`.

Runner lịch sử cần hai file prediction/candidate do người chạy cung cấp:

```bash
PYTHONPATH=. .venv/bin/python scripts/run_curator_router_benchmark.py \
  --candidates <candidate_jsonl> \
  --deepseek <deepseek_jsonl>
```

Component này chưa có runner production tự tạo predictions và chưa được đăng ký như một benchmark
runnable độc lập trong suite hiện tại.
