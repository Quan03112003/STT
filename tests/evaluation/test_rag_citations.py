import json
from pathlib import Path

from src.evaluation.rag_benchmark import (
    append_result,
    classify_failures,
    load_completed_keys,
    load_metric_checkpoints,
)
from src.evaluation.rag_citations import parse_stable_citations, stable_citation_metrics
from src.evaluation.rag_golden import RagGoldenCase


def _candidate(*, answerable: bool | None = True) -> RagGoldenCase:
    return RagGoldenCase.model_validate(
        {
            "schema_version": "rag_golden_v1",
            "case_id": "c1",
            "evidence_tier": "candidate",
            "auth": {"user_id": None},
            "request": {
                "message": "Câu hỏi",
                "history": [],
                "conversation_id": None,
                "job_id": None,
                "meeting_id": None,
            },
            "reference_answer": None,
            "gold": {
                "answerable": answerable,
                "facts": [{"id": "11111111-1111-1111-1111-111111111111"}],
                "evidence": [],
                "expected_citations": [],
                "acl_expectation": {
                    "allowed_source_ids": [],
                    "forbidden_source_ids": [],
                },
            },
            "evaluation": {
                "question_type": None,
                "is_followup": False,
                "is_cross_segment": None,
                "difficulty": "easy",
                "split": None,
                "human_reviewed": False,
            },
        }
    )


def test_ordinal_maps_to_stable_fact_uuid() -> None:
    facts = [
        {"id": "11111111-1111-1111-1111-111111111111"},
        {"id": "22222222-2222-2222-2222-222222222222"},
    ]
    parsed = parse_stable_citations("Ý thứ hai [F2], lỗi [F9].", facts)
    assert parsed[0].displayed_ordinal == "[F2]"
    assert parsed[0].stable_fact_id == "22222222-2222-2222-2222-222222222222"
    assert parsed[1].stable_fact_id is None
    assert parsed[1].resolution_error == "position_out_of_range"


def test_stable_citation_precision_recall_and_coverage() -> None:
    expected = "11111111-1111-1111-1111-111111111111"
    parsed = parse_stable_citations(
        "Đúng [F1]. Sai [F2]. Không nguồn.",
        [{"id": expected}, {"id": "22222222-2222-2222-2222-222222222222"}],
    )
    metrics = stable_citation_metrics(
        answer="Đúng [F1]. Sai [F2]. Không nguồn.",
        parsed_citations=parsed,
        expected_fact_ids=[expected],
    )
    assert metrics["citation_precision"] == 0.5
    assert metrics["citation_recall"] == 1.0
    assert metrics["citation_coverage"] == 2 / 3
    assert metrics["unsupported_claim_rate"] is None


def test_negative_case_failure_is_deterministic() -> None:
    labels = classify_failures(
        case=_candidate(answerable=False),
        selected_fact_ids=[],
        selected_source_ids=[],
        pre_rerank_ids=[],
        post_rerank_ids=[],
        dense_available=True,
        answer="Ngân sách là 200 triệu.",
        citation_metrics={"citation_precision": 1.0, "citation_coverage": 0.0},
        answer_correct=False,
    )
    assert "false_answer_on_negative" in labels
    assert "retrieval_miss" not in labels


def test_checkpoint_resume_ignores_failed_rows(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    append_result(path, {"status": "error", "case_id": "c1", "variant": "v1"})
    append_result(path, {"status": "ok", "case_id": "c2", "variant": "v1"})
    append_result(
        path,
        {
            "status": "ok",
            "case_id": "c3",
            "variant": "v1",
            "metrics": {"ragas": {"status": "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"}},
        },
    )
    assert load_completed_keys(path) == {("c2", "v1")}
    assert len([json.loads(line) for line in path.read_text().splitlines()]) == 3


def test_metric_checkpoint_loader_is_scoped_to_run_and_success(tmp_path: Path) -> None:
    path = tmp_path / "ragas_checkpoints.jsonl"
    append_result(
        path,
        {
            "status": "success",
            "run_id": "run-1",
            "case_id": "c1",
            "variant": "v1",
            "metric": "ragas_faithfulness",
            "value": 0.75,
        },
    )
    append_result(
        path,
        {
            "status": "success",
            "run_id": "other-run",
            "case_id": "c1",
            "variant": "v1",
            "metric": "ragas_answer_accuracy",
            "value": 1.0,
        },
    )
    assert load_metric_checkpoints(path, run_id="run-1") == {
        ("c1", "v1"): {"ragas_faithfulness": 0.75}
    }
