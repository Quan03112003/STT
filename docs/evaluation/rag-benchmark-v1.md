# RAG Golden V1 and benchmark runner

`rag_golden_v1` is JSONL: one complete QA case per non-empty line. The executable
contract is `src/evaluation/rag_golden.py`.

## Contract boundaries

- `auth` and `request` reproduce production input. History roles are only `user` and `ai`.
- At most one of `conversation_id`, `job_id`, and `meeting_id` may be active.
- `gold` and `evaluation` are annotation-only and are never sent to the chat API.
- Facts use stable `facts.id` UUIDs. `[F1]` is only a displayed ordinal.
- There are no document/chunk IDs because production retrieves Facts.
- Candidate rows may contain pending `null` fields. A `human_gold` row is rejected until
  auth, reference answer, answerability, evidence, expected citations, and review metadata
  are complete.

## Candidate conversion

```bash
python -m scripts.convert_retrieval_to_rag_candidates
```

Outputs:

- `data/evaluation/rag_golden_candidate_v1.jsonl`
- `data/evaluation/rag_golden_review_v1.csv`

The converter never drafts answers and never marks a row `human_gold`.

## Benchmark

```bash
python -m scripts.run_rag_benchmark \
  --gold data/evaluation/rag_golden_v1.jsonl
```

Gemini/RAGAS is disabled by default. It can only be enabled explicitly:

```bash
python -m scripts.run_rag_benchmark \
  --gold data/evaluation/rag_golden_v1.jsonl \
  --enable-ragas
```

Results are append-only JSONL. Successful `(case_id, variant)` keys are checkpoints and
are skipped on resume. Failed rows remain isolated and eligible for a later retry. The run
manifest freezes dataset/corpus hashes, git commit, variants, judge flag, and model/backend
configuration; a mismatch requires a new output directory.

## Metric migration note

`src.evaluation.metrics.rag_citation_metrics` is legacy and compares `F1`/`M1` display
labels. Historical reports continue to use it unchanged. New runs use
`src.evaluation.rag_citations.stable_citation_metrics`, after mapping every ordinal to a
stable Fact/message source UUID. Unsupported-claim rate stays `null` unless human or judge
claim-support labels exist; citation validity is not treated as semantic entailment.
