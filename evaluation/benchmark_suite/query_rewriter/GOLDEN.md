# Golden

- Dataset: `Finetune/QueryRewriter/benchmarks/stage1_v1/queryrewriter_benchmark_v1.jsonl`
- Size: 61 cases, 48 unique relevant Fact IDs
- SHA256: `bf63779f3812317cc7e65b082c835a8720acd3caf74a70cf52ac555a1d75bcef`
- Status: FROZEN human retrieval labels; previously consumed for model selection

Labels identify relevant stable Fact UUIDs, not preferred rewrite strings. Never tune another model
against these rows and then describe the resulting score as unseen test performance.

