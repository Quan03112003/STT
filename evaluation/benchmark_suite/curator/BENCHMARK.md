# Benchmark

Dataset: Government Benchmark V1  
Version: Curator Router Benchmark V1  
Git commit: recorded by original artifact  
Date: imported 2026-09-02  
Model/backend: checkpoint-22 routed Qwen plus production guard

## Main results

| System | WER | Severe |
|---|---:|---:|
| Raw | 0.0888 | 0 |
| DeepSeek + guard | **0.0708** | 0 |
| Qwen-all + guard | 0.0867 | 4 |
| Routed-Qwen + guard | 0.0871 | 2 |

## Important failures

Routed Qwen introduces unsupported entities/numbers and two severe regressions. Its threshold does
not transfer to the Workshop confidence distribution.

## Conclusion

Keep the router disabled and Curator checkpoint in SHADOW; DeepSeek remains the supported path.
