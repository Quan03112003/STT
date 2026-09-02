# Benchmark

Dataset: VinaVoice Auto-fill Golden V1 FINAL  
Version: `minutes_autofill_golden_v1`  
Run: `results/2026-09-02_production_v3/`  
Git commit: `f0f67735caaace1b2efa7b210a60ee8d8995d236`  
Model/backend: production TemplateParser + FieldMapper + MinutesFieldResolver + DOCX exporter

## Main results

| Layer | Primary metrics |
|---|---|
| TemplateParser | detection P/R/F1 0.7784 / 0.6373 / 0.7008; field-key 0.6373; type 0.7923; role 0.4286 (n=91); route 0.8333 |
| FieldMapper | action accuracy 0.7671; macro-F1 0.2917; normalized value 0.7671; wrong_auto_fill_rate **1.0000 (2/2)** |
| MinutesFieldResolver | action accuracy 0.9008; macro-F1 0.8967; normalized value 0.8244; wrong_auto_fill_rate **0.4800 (24/50)** |
| Full E2E | action accuracy 0.7794; macro-F1 0.7575; normalized value 0.6863; wrong_auto_fill_rate **0.4483 (13/29)** |

E2E citation/evidence binding is 0.8971, REVIEW→AUTO_FILL violation is 0.0159 and unsupported
value rate is 0.0172. All 30 generated DOCX files open and render successfully; remaining
placeholders are 0. Correct field placement is 0.4000 and layout preservation is **0.0000**.
Generated files and hashes are under `results/2026-09-02_production_v3/generated_docx/`.

## Important failures

The FieldMapper slice contains 73 applicable fields but no Golden AUTO_FILL support, so its
AUTO_FILL precision/recall/F1 is 0 and the 2 predicted AUTO_FILL values are both unsafe. Production
TemplateParser also emitted out-of-contract person-role values (`EXECUTOR`, `UNKNOWN`) during the
run. The benchmark completed without changing production behavior or Golden labels.
