# Bảng đánh giá theo Evaluation Strategy

| Thành phần | Dataset | Metric | Kết quả | Ngưỡng | Trạng thái |
|---|---|---|---:|---:|---|
| PhoWhisper | chưa đủ | `raw_wer` | — | ≤ 0.20 | **BLOCKED** |
| Curator | chưa đủ | `cleaned_wer` | — | ≤ 0.18 | **BLOCKED** |
| Curator | chưa đủ | `wer_absolute_improvement` | — | ≥ 0.00 | **BLOCKED** |
| Curator | chưa đủ | `one_to_one_mapping` | — | ≥ 1.00 | **BLOCKED** |
| Curator | chưa đủ | `timestamp_integrity` | — | ≥ 1.00 | **BLOCKED** |
| Curator | chưa đủ | `terminology_hallucination_rate` | — | ≤ 0.02 | **BLOCKED** |
| Analyst | chưa đủ | `segment_id_accuracy` | 0.0000 | ≥ 1.00 | **BLOCKED** |
| Analyst | chưa đủ | `verbatim_quote_accuracy` | 0.0000 | ≥ 1.00 | **BLOCKED** |
| Critic | chưa đủ | `macro_f1` | 0.0000 | ≥ 0.80 | **BLOCKED** |
| FactExtractor | chưa đủ | `segment_id_accuracy` | 0.0000 | ≥ 1.00 | **BLOCKED** |
| FactExtractor | chưa đủ | `verbatim_quote_accuracy` | 0.0000 | ≥ 1.00 | **BLOCKED** |
| FieldMapper | chưa đủ | `verbatim_match_rate` | 0.0000 | ≥ 0.80 | **BLOCKED** |
| FieldMapper | chưa đủ | `normalization_accuracy` | 0.0000 | ≥ 0.90 | **BLOCKED** |
| TemplateFieldParser | chưa đủ | `labeling_accuracy` | 0.0000 | ≥ 0.90 | **BLOCKED** |
| TemplateFieldParser | chưa đủ | `type_classification_accuracy` | 0.0000 | ≥ 0.95 | **BLOCKED** |
| Highlighter | chưa đủ | `semantic_independence_rate` | 0.0000 | ≥ 0.90 | **BLOCKED** |
| Highlighter | chưa đủ | `budget_compliance` | 0.0000 | ≥ 1.00 | **BLOCKED** |
| QueryRewriter | chưa đủ | `entity_recall` | 1.0000 | ≥ 0.95 | **BLOCKED** |
| QueryRewriter | chưa đủ | `standalone_query_rate` | 0.0000 | ≥ 0.90 | **BLOCKED** |
| ChatRAG | chưa đủ | `citation_precision` | 0.0000 | ≥ 0.95 | **BLOCKED** |
| ChatRAG | chưa đủ | `claim_citation_coverage` | 0.0000 | ≥ 1.00 | **BLOCKED** |

> `BLOCKED` nghĩa là thiếu human ground truth hoặc chưa có case; không được diễn giải thành model fail.
