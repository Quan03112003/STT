# Benchmark

Dataset: Government Benchmark V1  
Version: RiskAssessor V2.3, threshold 0.29  
Git commit: recorded by original artifact  
Date: imported 2026-09-02  
Model/backend: frozen production routing head

## Main results

| Metric | Score |
|---|---:|
| Quality retained | 1.0000 |
| Need-Curator precision | 0.4762 |
| Need-Curator recall | 1.0000 |
| DeepSeek call rate | 0.8182 |
| Call reduction | 0.1818 |
| Routed WER | 0.0710 |
| Severe regressions | 0 |

## Important failures

There were 33 false-positive routing decisions; cost reduction is limited on this Government set.

## Conclusion

The frozen head preserves all measured quality, with modest call reduction.

