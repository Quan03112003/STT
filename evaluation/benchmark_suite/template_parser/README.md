# TemplateParser

Detects placeholders and maps them to canonical field keys, types and roles. Current verified
artifact is DEVELOPMENT_ONLY, not promotion-quality. Latest canonical field-key accuracy: 0.6970.
Original report: `Finetune/TemplateParser/benchmarks/golden_v1/REPORT.md`.

Runner lịch sử:

```bash
PYTHONPATH=. .venv/bin/python scripts/eval_templateparser_v5_contract_v1.py
```

Runner này ghi kết quả vào đường dẫn cố định dưới `Finetune/TemplateParser/`; không dùng nó như một
suite run mới nếu chưa tách output theo run ID. Để đo TemplateParser theo luồng production hiện tại,
chạy [benchmark AutoFill](../autofill/README.md).
