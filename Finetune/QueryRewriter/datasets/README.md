# QueryRewriter — datasets

Không có file dữ liệu nào ở đây, và đó là cố ý.

| Vai trò | Đường dẫn thật | Vì sao không nằm ở đây |
|---|---|---|
| TRAIN | ViWiki 20.000 cặp, ở workspace huấn luyện gốc | Không cần để deploy; sha256 nguồn đã chốt trong `../configs/LOCKED.json` |
| **GOLDEN / EVAL** | `data/evaluation/golden_retrieval.jsonl` (61 ca) | `data/` bị gitignore; chứa UUID và nội dung nội bộ |
| Dự đoán benchmark | `data/evaluation/golden_v2_benchmark_predictions.jsonl` | như trên |

Manifest có hash + nguồn: [`../benchmarks/golden_v2/golden_retrieval_manifest.json`](../benchmarks/golden_v2/golden_retrieval_manifest.json).
Cách lấy lại trên máy mới: [`../benchmarks/golden_v2/README.md`](../benchmarks/golden_v2/README.md).
