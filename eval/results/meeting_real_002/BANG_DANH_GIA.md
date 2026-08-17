# Bảng đánh giá theo Evaluation Strategy

| Thành phần | Dataset | Metric | Kết quả | Ngưỡng | Trạng thái |
|---|---|---|---:|---:|---|
| PhoWhisper | human_gold | `raw_wer` | 0.1751 | ≤ 0.20 | **PASS** |
| Curator | human_gold | `cleaned_wer` | 0.1469 | ≤ 0.18 | **PASS** |
| Curator | human_gold | `wer_absolute_improvement` | 0.0282 | ≥ 0.00 | **PASS** |
| Curator | human_gold | `one_to_one_mapping` | 1.0000 | ≥ 1.00 | **PASS** |
| Curator | human_gold | `timestamp_integrity` | 1.0000 | ≥ 1.00 | **PASS** |
| Curator | human_gold | `terminology_hallucination_rate` | 0.0000 | ≤ 0.02 | **PASS** |
| Analyst | human_gold | `segment_id_accuracy` | 1.0000 | ≥ 1.00 | **PASS** |
| Analyst | human_gold | `verbatim_quote_accuracy` | 1.0000 | ≥ 1.00 | **PASS** |
| Critic | human_gold | `macro_f1` | 0.0000 | ≥ 0.80 | **BLOCKED** |
| FactExtractor | human_gold | `segment_id_accuracy` | 1.0000 | ≥ 1.00 | **PASS** |
| FactExtractor | human_gold | `verbatim_quote_accuracy` | 1.0000 | ≥ 1.00 | **PASS** |
| FieldMapper | human_gold | `verbatim_match_rate` | 0.0000 | ≥ 0.80 | **BLOCKED** |
| FieldMapper | human_gold | `normalization_accuracy` | 0.0000 | ≥ 0.90 | **BLOCKED** |
| TemplateFieldParser | human_gold | `labeling_accuracy` | 0.0000 | ≥ 0.90 | **BLOCKED** |
| TemplateFieldParser | human_gold | `type_classification_accuracy` | 0.0000 | ≥ 0.95 | **BLOCKED** |
| Highlighter | human_gold | `human_label_coverage` | 1.0000 | ≥ 1.00 | **FAIL** |
| Highlighter | human_gold | `semantic_independence_rate` | 0.0000 | ≥ 0.90 | **FAIL** |
| Highlighter | human_gold | `budget_compliance` | 1.0000 | ≥ 1.00 | **FAIL** |
| QueryRewriter | human_gold | `entity_recall` | 1.0000 | ≥ 0.95 | **FAIL** |
| QueryRewriter | human_gold | `standalone_query_rate` | 0.8500 | ≥ 0.90 | **FAIL** |
| ChatRAG | human_gold | `citation_precision` | 1.0000 | ≥ 0.95 | **FAIL** |
| ChatRAG | human_gold | `claim_citation_coverage` | 0.7353 | ≥ 1.00 | **FAIL** |

> `BLOCKED` nghĩa là thiếu human ground truth hoặc chưa có case; không được diễn giải thành model fail.
