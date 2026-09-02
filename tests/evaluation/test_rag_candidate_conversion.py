import csv
from pathlib import Path

from scripts.convert_retrieval_to_rag_candidates import (
    convert_case,
    write_candidates,
    write_review_csv,
)
from src.evaluation.rag_golden import (
    load_legacy_retrieval_cases,
    load_rag_golden_jsonl,
)


def test_convert_real_61_cases_without_promoting_to_gold(tmp_path: Path) -> None:
    source = Path("data/evaluation/golden_retrieval.jsonl")
    rows, _ = load_legacy_retrieval_cases(source)
    cases = [convert_case(row) for row in rows]
    output = tmp_path / "candidates.jsonl"
    review = tmp_path / "review.csv"
    write_candidates(cases, output)
    write_review_csv(cases, rows, review)

    loaded = load_rag_golden_jsonl(output, require_human_gold=False)
    assert len(loaded) == 61
    assert all(case.evidence_tier == "candidate" for case in loaded)
    assert all(case.evaluation.human_reviewed is False for case in loaded)
    assert sum(case.evaluation.is_followup for case in loaded) == 46
    assert all(turn.role in {"user", "ai"} for case in loaded for turn in case.request.history)

    with review.open(encoding="utf-8") as stream:
        review_rows = list(csv.DictReader(stream))
    assert len(review_rows) == 61
    assert all(row["human_review_status"] == "pending" for row in review_rows)
    assert all(not row["approved_reference_answer"] for row in review_rows)
