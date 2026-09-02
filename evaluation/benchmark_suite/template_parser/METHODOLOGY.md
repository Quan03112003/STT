# Methodology

```text
Production-scanner candidate → deployed TemplateParser → schema validation
→ compare placeholder, field_key, field_type and person_role to canonical labels
```

Malformed output counts as failure. No evaluation-fitted alias mapping is allowed. Parser-route and
batch-failure behavior are reported separately.

