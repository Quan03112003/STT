# RAG / RAGAS

Evaluates retrieval variants, answer generation, stable Fact/evidence citations and optional RAGAS.
The canonical runner is `scripts/run_rag_benchmark.py`; paid RAGAS is off unless
`--enable-ragas` is explicit. Production generation/citation completed on all 35 Human Golden
cases. RAGAS is `RESUMABLE_EXTERNAL_QUOTA_BLOCKER` after Gemini exhausted its daily quota; the
35 stored answers can resume without regeneration. Results are indexed in `BENCHMARK.md`.
