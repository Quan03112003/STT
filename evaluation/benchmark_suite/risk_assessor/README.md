# RiskAssessor

Routes transcript segments to Curator when predicted correction value justifies an external call.
Golden: Government Benchmark V1. Status: FINAL at frozen threshold 0.29. Latest quality retained:
1.0000. Original report: `Finetune/RiskAssessor/benchmarks/router_v23/REPORT.md`.

Scorer lịch sử dự kiến chạy bằng:

```bash
PYTHONPATH=. .venv/bin/python scripts/benchmark_router_v23_govbench.py
```

Hiện lệnh này **chưa runnable** vì file
`Finetune/RiskAssessor/benchmarks/router_v23/frozen_threshold.json` mà runner yêu cầu không có trong
repository. Kết quả đã công bố vẫn đọc được từ `govbench_result.json`, nhưng cần phục hồi artifact
threshold có provenance trước khi tái chạy. Đây cũng không phải production inference runner. Không
điều chỉnh lại threshold 0.29 trên chính Golden này rồi báo cáo như blind benchmark.
