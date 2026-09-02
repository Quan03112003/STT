import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.evaluation.rag_golden import (
    RagGoldenCase,
    RagGoldenError,
    load_legacy_retrieval_cases,
    load_rag_golden_jsonl,
)


def candidate_payload() -> dict:
    return {
        "schema_version": "rag_golden_v1",
        "case_id": "case_001",
        "evidence_tier": "candidate",
        "auth": {"user_id": None},
        "request": {
            "message": "Ai phụ trách?",
            "history": [{"role": "user", "content": "Kế hoạch là gì?"}],
            "conversation_id": None,
            "job_id": None,
            "meeting_id": None,
        },
        "reference_answer": None,
        "gold": {
            "answerable": None,
            "facts": [{"id": "11111111-1111-1111-1111-111111111111"}],
            "evidence": [],
            "expected_citations": [],
            "acl_expectation": {"allowed_source_ids": [], "forbidden_source_ids": []},
        },
        "evaluation": {
            "question_type": None,
            "is_followup": True,
            "is_cross_segment": None,
            "difficulty": "medium",
            "split": None,
            "human_reviewed": False,
            "needs_rewrite": True,
        },
        "pending_annotation": ["reference_answer"],
    }


def test_candidate_contract_accepts_pending_human_fields() -> None:
    case = RagGoldenCase.model_validate(candidate_payload())
    assert case.schema_version == "rag_golden_v1"
    assert case.gold_fact_ids[0].hex == "11111111111111111111111111111111"


def test_history_only_accepts_user_or_ai() -> None:
    payload = candidate_payload()
    payload["request"]["history"][0]["role"] = "assistant"
    with pytest.raises(ValidationError, match="user.*ai"):
        RagGoldenCase.model_validate(payload)


def test_scope_allows_zero_or_one_but_rejects_two() -> None:
    payload = candidate_payload()
    payload["request"]["conversation_id"] = "22222222-2222-2222-2222-222222222222"
    payload["request"]["job_id"] = "33333333-3333-3333-3333-333333333333"
    with pytest.raises(ValidationError, match="at most one"):
        RagGoldenCase.model_validate(payload)


def test_human_gold_cannot_be_promoted_while_pending() -> None:
    payload = candidate_payload()
    payload["evidence_tier"] = "human_gold"
    with pytest.raises(ValidationError, match="human_gold row is incomplete"):
        RagGoldenCase.model_validate(payload)


def test_jsonl_loader_and_duplicate_guard(tmp_path: Path) -> None:
    payload = candidate_payload()
    path = tmp_path / "candidate.jsonl"
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    cases = load_rag_golden_jsonl(path, require_human_gold=False)
    assert [case.case_id for case in cases] == ["case_001"]
    with pytest.raises(RagGoldenError, match="evidence_tier must be human_gold"):
        load_rag_golden_jsonl(path)

    path.write_text(json.dumps(payload) + "\n" + json.dumps(payload) + "\n", encoding="utf-8")
    with pytest.raises(RagGoldenError, match="duplicate case_id"):
        load_rag_golden_jsonl(path, require_human_gold=False)


def test_legacy_retrieval_jsonl_is_canonical_input_for_old_runner(tmp_path: Path) -> None:
    row = {
        "case_id": "gold_001",
        "original_query": "Câu hỏi",
        "gold_relevant_ids": ["11111111-1111-1111-1111-111111111111"],
    }
    path = tmp_path / "retrieval.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    rows, defaults = load_legacy_retrieval_cases(path)
    assert rows == [row]
    assert defaults == {}
