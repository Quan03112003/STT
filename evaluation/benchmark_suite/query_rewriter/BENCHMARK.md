# Benchmark

Dataset: Golden Retrieval V2 (61)  
Version: Stage-1 production adapter  
Git commit: recorded in original frozen run  
Date: imported 2026-09-02  
Model/backend: Qwen2.5-7B-Instruct Stage-1 LoRA

## Main results

| Metric | Score |
|---|---:|
| Hit@1 | 0.9180 |
| Hit@3 | 0.9672 |
| Hit@5 | 0.9836 |
| Hit@10 | 0.9836 |
| MRR | 0.9432 |

## Important failures

Two of 61 cases were harmed; `gold_019` dropped from rank 9 to not found. Stage-2 is archived and
rejected. The benchmark was already used for selection.

## Conclusion

The production Stage-1 improves retrieval materially over no rewrite, but the cached DeepSeek
fallback scored higher and faster in the same artifact.

