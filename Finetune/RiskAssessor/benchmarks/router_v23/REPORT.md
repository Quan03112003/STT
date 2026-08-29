# Risk Assessor V2.3 router benchmark

Threshold **0.29**, rule: lowest call_rate with quality_retained>=0.95.

Selected on 281 V2.3 dev rows ({'government_measured': 88, 'fleurs_measured': 193}), excluding workshop. Government BenchmarkV1 never used for selection.


## Step 3 - Workshop, identical 254 rows scored by BOTH models

| metric | V2.1 | V2.3 |
|---|---|---|
| RAW WER | 0.1151 | 0.1151 |
| DeepSeek-All WER | 0.1060 | 0.1060 |
| Routed WER | 0.1137 | 0.1117 |
| quality_retained | 0.1510 | 0.3768 |
| DeepSeek call rate | 0.2913 | 0.3071 |
| call reduction | 0.7087 | 0.6929 |
| Need-Curator precision | 0.5676 | 0.6154 |
| Need-Curator recall | 0.4038 | 0.4615 |
| false negatives | 44 | 40 |
| false positives | 58 | 58 |
| severe regressions | 0 | 0 |

### Matched DeepSeek budget (calibration-free ranking comparison)

| budget | V2.1 routed WER | V2.1 qual | V2.3 routed WER | V2.3 qual |
|---|---|---|---|---|
| 20% | 0.1147 | 0.0412 | 0.1126 | 0.2746 |
| 30% | 0.1137 | 0.1510 | 0.1118 | 0.3631 |
| 40% | 0.1120 | 0.3432 | 0.1099 | 0.5690 |
| 50% | 0.1103 | 0.5279 | 0.1093 | 0.6372 |
| 60% | 0.1084 | 0.7338 | 0.1086 | 0.7134 |
| 70% | 0.1075 | 0.8308 | 0.1072 | 0.8712 |
| 80% | 0.1064 | 0.9521 | 0.1061 | 0.9929 |

## Step 4 - Government BenchmarkV1 (77), evaluated ONCE at the frozen threshold

| metric | value |
|---|---|
| RAW WER | 0.0889 |
| DeepSeek-All WER | 0.0710 |
| Routed WER | 0.0710 |
| quality_retained | 1.0000 |
| DeepSeek call rate | 0.8182 |
| call reduction | 0.1818 |
| Need-Curator precision | 0.4762 |
| Need-Curator recall | 1.0000 |
| false negatives | 0 |
| false positives | 33 |
| severe regressions | 0 |

All 14 rows the router kept as RAW are rows where DeepSeek would have changed WER by exactly 0.0, so quality_retained = 1.0 is real, not a rounding artifact.

