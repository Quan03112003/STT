# VinaVoice Benchmark Suite

One reproducible workspace for the major production AI components. Golden labels are copied,
never moved, and their original paths and hashes are recorded in `benchmark_registry.json`.

| Component | Golden | Main metrics | Status | Latest result |
|---|---|---|---|---|
| QueryRewriter | Golden Retrieval V2, 61 cases | Hit@K, Recall@K, MRR | FINAL | Hit@1 0.9180, MRR 0.9432; consumed for selection |
| TemplateParser | Contract V1, 34 rows | detection F1, field key/type/role | DEVELOPMENT_ONLY | post-prompt-fix field-key accuracy 0.6970 |
| RiskAssessor | Government Benchmark V1, 77 rows | quality retained, routing P/R, WER | FINAL | quality retained 1.0000 |
| Curator | Government Benchmark V1, 77 rows | WER, severe regressions | SHADOW | routed Qwen WER 0.0871; not promotion-ready |
| FactExtractor | Closed-world V2, 30 meetings / 778 facts | fact P/R/F1, grounding | DEVELOPMENT_ONLY | F1 0.1661; taxonomy sign-off caveat |
| AutoFill | Golden V1, 30 records / 204 fields | wrong auto-fill rate, action F1 | FINAL | full E2E complete; wrong-auto-fill 0.4483 |
| RAG / RAGAS | 35 Human Golden | retrieval, citation, RAGAS | BLOCKED | generation/citation complete; RAGAS quota-resumable |

Start with [BENCHMARK_SUMMARY.md](BENCHMARK_SUMMARY.md). Each component contains `GOLDEN.md`,
`METHODOLOGY.md`, `BENCHMARK.md`, compact results, and rerun instructions.
