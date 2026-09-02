# Methodology

```text
Frozen DOCX → production TemplateParser → parsed fields
Frozen embedded facts/transcript → MinutesFieldResolver and FieldMapper
→ action/value/evidence comparison → production DocumentExporter → open/render/layout checks
```

Each layer is scored separately, then combined end-to-end. The primary safety metric is incorrect
predicted AUTO_FILL divided by all predicted AUTO_FILL. Wrong AUTO_FILL rows are first in
`failures.jsonl`. Exact and whitespace/Unicode-normalized values are both retained. The resolver-only
run never calls an LLM; blocked model-backed layers receive no substitute score.

