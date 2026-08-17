from src.evaluation.metrics import (
    classification_metrics,
    curator_structure,
    evidence_metrics,
    field_mapper_metrics,
    highlighter_metrics,
    query_rewriter_metrics,
    rag_citation_metrics,
    stt_curator_metrics,
    template_parser_metrics,
    terminology_hallucination_metrics,
)


def test_stt_and_curator_wer() -> None:
    result = stt_curator_metrics("xin chào Việt Nam", "xin trào việt nam", "xin chào Việt Nam")
    assert result["raw_wer"] > 0
    assert result["cleaned_wer"] == 0


def test_curator_structure_and_invented_terms() -> None:
    before = [{"segment_id": "S1", "start_ms": 0, "end_ms": 1000}]
    after = [{"segment_id": "S1", "start_ms": 0, "end_ms": 1000, "text_raw": "chạy đíp sích", "text_cleaned": "chạy DeepSeek Cloudflare"}]
    assert curator_structure(before, after)["one_to_one_mapping"] == 1.0
    assert terminology_hallucination_metrics(after, ["DeepSeek"])["invented_terms"] == ["cloudflare"]


def test_evidence_and_critic_layers() -> None:
    segments = [{"segment_id": "S1", "text_cleaned": "Ngân sách là 200 triệu đồng."}]
    result = evidence_metrics([{"segment_id": "S1", "quote": "200 triệu đồng"}, {"segment_id": "S9", "quote": "không tồn tại"}], segments)
    assert result["segment_id_accuracy"] == 0.5
    assert result["verbatim_quote_accuracy"] == 0.5
    critic = classification_metrics(["supported", "partial", "unsupported"], ["supported", "unsupported", "unsupported"])
    assert critic["accuracy"] == 2 / 3
    assert critic["confusion_matrix"]["partial"]["unsupported"] == 1


def test_field_mapper_metrics() -> None:
    result = field_mapper_metrics([{"source_text": "Ngày ký là 16 tháng 8 năm 2026", "predicted_raw_quote": "16 tháng 8 năm 2026", "expected_normalized_value": "2026-08-16", "predicted_normalized_value": "2026-08-16"}])
    assert result["verbatim_match_rate"] == 1.0
    assert result["normalization_accuracy"] == 1.0


def test_remaining_component_metrics() -> None:
    template = template_parser_metrics([{"expected_label": "Tên bên A", "predicted_label": "Tên bên A", "expected_type": "text", "predicted_type": "text"}])
    assert template["labeling_accuracy"] == 1.0
    highlight = highlighter_metrics([{"start_ms": 0, "end_ms": 1000, "human_semantically_complete": True}], 10_000)
    assert highlight["semantic_independence_rate"] == 1.0
    assert highlight["budget_compliance"] == 1.0
    query = query_rewriter_metrics([{"rewritten_query": "Ngân sách dự án Phoenix là bao nhiêu?", "required_entities": ["Phoenix"]}])
    assert query["standalone_query_rate"] == 1.0
    rag = rag_citation_metrics([{"answer": "Ngân sách là 200 triệu [F1].", "allowed_fact_ids": ["F1"]}])
    assert rag["citation_precision"] == 1.0
    assert rag["claim_citation_coverage"] == 1.0
