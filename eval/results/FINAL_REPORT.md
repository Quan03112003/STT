# 📊 BẢNG KẾT QUẢ EVALUATION THEO YÊU CẦU LEADER

> **BLOCKED** = chưa đủ ground truth / semantic label / trace thật.

```text
PHOWHISPER
WER Raw                 69.95%

CURATOR
WER Cleaned             68.19%
WER Improvement         1.76 pp
Structural Integrity    100.00%
Hallucinated Term Rate  0.00%

QUERY REWRITER
Independent Query Acc   85.00%
Entity Preservation     100.00%

CHAT RAG
Faithfulness            100.00%
Citation Precision      100.00%
Citation Coverage       73.53%
Unsupported Claim Rate  0.00%

ANALYST / CRITIC
Tier 1 Pass Rate        100.00%
Tier 2 Pass Rate        100.00%
Tier 3 Accuracy         94.44%
Macro F1                94.41%

FIELD MAPPER
Verbatim Match Rate     70.00%
Normalization Accuracy  80.00%

TEMPLATE FIELD PARSER
Labeling Accuracy       100.00%
Type Accuracy           100.00%

HIGHLIGHTER
Semantic Independence   50.00%
Budget Compliance       100.00%

LANGFUSE
Trace count             20
Failed traces           0
p95 LLM latency         2770 ms
```

## 📌 Evidence Coverage

- **Files metrics:** 2
- **RAG claims có semantic label:** 38
- **FieldMapper cases:** 10
- **TemplateFieldParser cases:** 20
- **Langfuse traces:** 20
