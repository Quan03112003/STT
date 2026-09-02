# VinaVoice Benchmark Summary

| Component | Golden size | Primary metric | Score | Status |
|---|---:|---|---:|---|
| QueryRewriter | 61 cases | MRR | 0.9432 | FINAL |
| TemplateParser | 34 rows | field-key exact accuracy | 0.6970 | DEVELOPMENT_ONLY |
| RiskAssessor | 77 segments | quality retained | 1.0000 | FINAL |
| Curator | 77 segments | routed-Qwen WER | 0.0871 | SHADOW |
| FactExtractor | 30 meetings / 778 facts | Fact F1 | 0.1661 | DEVELOPMENT_ONLY |
| AutoFill TemplateParser | 30 records / 204 fields | field detection F1 | 0.7008 | FINAL |
| AutoFill FieldMapper | 73 applicable fields | action macro-F1 | 0.2917 | FINAL |
| MinutesFieldResolver | 131 applicable fields | wrong_auto_fill_rate | 0.4800 | FINAL |
| AutoFill E2E | 30 records / 204 fields | action macro-F1 | 0.7575 | FINAL |
| RAG Retrieval | 35 Human Golden | MRR | 0.9714 | FINAL |
| RAG Generation/Citations | 7 TEST / 35 all | citation precision (TEST) | 0.3333 | FINAL |
| RAGAS | 35 Human Golden (7 test) | faithfulness / correctness | — | BLOCKED |

## QueryRewriter

Golden: Frozen Golden Retrieval V2, 61 human-labelled retrieval cases.

Key result: Hit@1 0.9180, Hit@3 0.9672, Hit@5 0.9836, MRR 0.9432. The no-rewrite
baseline was Hit@1 0.7213 and MRR 0.8032. Two cases were harmed. This Golden was already
used for model selection, so it is a validation benchmark rather than an unseen test.

## TemplateParser

The later valid post-serving-prompt-fix artifact was verified and is now canonical: schema validity
1.0000, placeholder F1 0.9851, canonical-vocabulary rate 0.9697, `field_key` exact 0.6970,
`field_type` 0.9697 and person-role accuracy 0.4444 (n=9). The former 0.0000 run is retained only
as superseded audit history. Status remains DEVELOPMENT_ONLY because the 34-row set has one
negative, covers 19/36 keys and cannot exclude training-corpus leakage.

## RiskAssessor

Golden: Government Benchmark V1, 77 segments, threshold 0.29 frozen on a separate 281-row
development set. Quality retained was 1.0000, need-Curator recall 1.0000, precision 0.4762,
and severe regressions 0. DeepSeek call rate was 0.8182.

## Curator

The verified Government-domain artifact rejects checkpoint-22 promotion: routed Qwen WER
0.0871 versus raw 0.0888 and DeepSeek 0.0708, with two severe regressions after guard. Status
remains SHADOW / NOT PROMOTION READY.

## FactExtractor

Production completed all 30 meetings: 1,932 predicted facts, 225 matched. Precision / Recall / F1
is 0.1165 / 0.2892 / 0.1661; hallucination rate is 0.8835, missed-fact rate 0.7108 and evidence
grounding accuracy 0.9600. Owner, due-date and numeric accuracy are 0.4314 / 0.0000 / 0.1951.
Status is DEVELOPMENT_ONLY because 409 added facts still use AI-mapped five-way taxonomy pending
strict human-only sign-off.

## AutoFill

The full production chain completed 30 records / 204 fields. TemplateParser detection F1 is 0.7008,
field-key exact 0.6373, field type 0.7923 and role accuracy 0.4286. FieldMapper action macro-F1 is
0.2917 and both predicted AUTO_FILL values are wrong (`wrong_auto_fill_rate=1.0000`). Resolver
retains action macro-F1 0.8967 and `wrong_auto_fill_rate=0.4800`. Full E2E action macro-F1 is 0.7575,
normalized value accuracy 0.6863 and `wrong_auto_fill_rate=0.4483`. All 30 DOCX files open/render,
but correct field placement is 0.4000 and layout preservation is 0.0000.

## RAG / RAGAS

The new review package contains 35 approved and 26 `needs_rework` cases. Exactly the 35 approved
rows were promoted to strict `human_gold`: 21 train, 7 validation (`dev` in the source review),
and 7 test; `RagGoldenCase` validation reports 35 valid / 0 errors. The 26 excluded rows remain
separate and unchanged.

Production generation/citation completed all 35 Human Golden cases. Retrieval MRR is 0.9714 overall
and 1.0000 on TEST. Citation precision / recall / coverage is 0.3762 / 0.4429 / 0.2392 overall and
0.3333 / 0.4286 / 0.2500 on TEST. Citation failure rate is 0.9429 overall and 1.0000 on TEST.

RAGAS is `RESUMABLE_EXTERNAL_QUOTA_BLOCKER`: Gemini hit its 20-request daily free-tier quota for
`gemini-3.6-flash` at `gold_001` / `faithfulness`, before any v4 judge metric completed. All 35
answers are durable, later judge calls were paused, and run ID `b42ea704bc5d9a256ec4` can resume
without regenerating answers. Faithfulness and answer correctness remain unavailable until quota or
key rotation; no metric is fabricated.

## Safety metrics

- FactExtractor `hallucination_rate`: 0.8835.
- FactExtractor `missed_fact_rate`: 0.7108.
- AutoFill E2E `wrong_auto_fill_rate`: 0.4483; resolver: 0.4800; FieldMapper: 1.0000.
- AutoFill `REVIEW_to_AUTO_FILL_violation_rate`: 0.2766.
- AutoFill E2E `unsupported_value_rate`: 0.0172.
- RAG citation failure rate: 1.0000 TEST / 0.9429 all Human Golden.
- RAG unsupported claim rate: unavailable; judge output is quota-blocked.
