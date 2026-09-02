# Benchmark

Dataset: TemplateParser Contract V1  
Version: checkpoint-77  
Git commit: recorded by original artifact  
Date: imported 2026-09-02  
Model/backend: Qwen3-4B-Instruct-2507 LoRA / Modal

## Canonical result: post-serving-prompt-fix

| Metric | Score |
|---|---:|
| Schema-valid rate | 1.0000 |
| Placeholder F1 | 0.9851 |
| field_key exact accuracy | **0.6970** |
| field_key canonical-vocabulary rate | 0.9697 |
| field_type accuracy | 0.9697 |
| person_role accuracy | 0.4444 (n=9) |

Source artifact: `Finetune/TemplateParser/benchmarks/golden_v1/_raw_eval_contract_v1.json`
(SHA256 `1daa85b7013092c5f2019bac919648adcf2839ef8d611f3f99ffa19bdddc932c`).
It records one production-style RPC over all 34 rows, 34 returned rows and no batch loss.

## Superseded result

The previous 0.0000 field-key result is retained at `template_parser/results/metrics.json`
for audit history only. It was generated before the serving prompt was restored to the
training contract and is `SUPERSEDED / DEVELOPMENT_ONLY`; it is no longer the canonical score.

## Important failures and limits

Nine rows still have the wrong field key; one prediction remains outside the canonical field-key
vocabulary. Person-role accuracy is only 4/9. The benchmark has 34 rows, one negative and coverage
of only 19/36 canonical keys; the actual checkpoint-77 training corpus remains unidentified.

## Conclusion

Useful for contract diagnostics only; not a FINAL benchmark or promotion signal.
