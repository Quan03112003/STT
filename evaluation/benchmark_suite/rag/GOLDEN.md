# Golden

- Human Golden: `golden/rag_golden_human_v1.jsonl`
- Schema: `rag_golden_v1`
- Size: 35 approved cases
- SHA256: `76d7a2ff7fa7a0f22abe5b53476f6e0e293bf45d743313154a1f14c0d6297246`
- Split: 21 train / 7 validation (`dev` in review source) / 7 test
- Validator: `RagGoldenCase`, 35 valid, 0 errors
- Evidence tier: `human_gold`

The source review contained 61 cases: only the 35 `approved` rows were promoted. The remaining
26 `needs_rework` rows are preserved in `golden/rag_golden_excluded_v1.csv`; none of their missing
answers, evidence or citations was invented. Exact provenance and hashes are frozen in
`golden/rag_golden_human_v1_manifest.json`.
