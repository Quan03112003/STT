"""Convert the frozen retrieval JSONL into non-Golden RAG annotation candidates."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from src.evaluation.rag_golden import (
    RAG_GOLDEN_SCHEMA_VERSION,
    RagGoldenCase,
    load_legacy_retrieval_cases,
)

REVIEW_COLUMNS = (
    "case_id",
    "question",
    "history",
    "gold_fact_ids",
    "gold_fact_contents",
    "reference_answer_candidate",
    "approved_reference_answer",
    "expected_fact_ids",
    "expected_evidence_source_ids",
    "expected_claim_citation_mapping",
    "auth_user_id",
    "scope_type",
    "scope_id",
    "answerable",
    "question_type",
    "human_review_status",
    "reviewer_notes",
)

PENDING_ANNOTATION = [
    "auth.user_id",
    "request.scope",
    "reference_answer",
    "gold.answerable",
    "gold.facts.content_and_production_fields",
    "gold.evidence",
    "gold.expected_citations",
    "gold.acl_expectation",
    "evaluation.question_type",
    "evaluation.is_cross_segment",
    "evaluation.split",
]


def _history(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    converted: list[dict[str, str]] = []
    for turn in rows:
        raw_role = str(turn.get("role") or "").casefold().strip()
        if raw_role == "user":
            role = "user"
        elif raw_role in {"ai", "assistant"}:
            role = "ai"
        else:
            raise ValueError(f"unsupported legacy history role: {raw_role!r}")
        converted.append({"role": role, "content": str(turn.get("content") or "").strip()})
    return converted


def convert_case(row: dict[str, Any]) -> RagGoldenCase:
    history = _history(list(row.get("conversation_history") or []))
    payload = {
        "schema_version": RAG_GOLDEN_SCHEMA_VERSION,
        "case_id": str(row["case_id"]),
        "evidence_tier": "candidate",
        "auth": {"user_id": None},
        "request": {
            "message": str(row["original_query"]),
            "history": history,
            "conversation_id": None,
            "job_id": None,
            "meeting_id": None,
        },
        "reference_answer": None,
        "gold": {
            "answerable": None,
            "facts": [{"id": value} for value in row["gold_relevant_ids"]],
            "evidence": [],
            "expected_citations": [],
            "acl_expectation": {
                "allowed_source_ids": [],
                "forbidden_source_ids": [],
            },
        },
        "evaluation": {
            "question_type": None,
            "is_followup": bool(history),
            "is_cross_segment": None,
            "difficulty": row.get("difficulty"),
            "split": None,
            "human_reviewed": False,
            "needs_rewrite": row.get("needs_rewrite"),
        },
        "pending_annotation": PENDING_ANNOTATION,
    }
    return RagGoldenCase.model_validate(payload)


def write_candidates(cases: list[RagGoldenCase], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for case in cases:
            stream.write(case.model_dump_json() + "\n")


def write_review_csv(
    cases: list[RagGoldenCase], legacy_rows: list[dict[str, Any]], path: Path
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    legacy_by_id = {str(row["case_id"]): row for row in legacy_rows}
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        for case in cases:
            legacy = legacy_by_id[case.case_id]
            fact_ids = [str(value) for value in case.gold_fact_ids]
            source_hint = str(legacy.get("source_id") or "")
            writer.writerow(
                {
                    "case_id": case.case_id,
                    "question": case.request.message,
                    "history": json.dumps(
                        [turn.model_dump() for turn in case.request.history],
                        ensure_ascii=False,
                    ),
                    "gold_fact_ids": json.dumps(fact_ids, ensure_ascii=False),
                    "gold_fact_contents": "",
                    "reference_answer_candidate": "",
                    "approved_reference_answer": "",
                    "expected_fact_ids": json.dumps(fact_ids, ensure_ascii=False),
                    "expected_evidence_source_ids": "",
                    "expected_claim_citation_mapping": "",
                    "auth_user_id": "",
                    "scope_type": "",
                    "scope_id": "",
                    "answerable": "",
                    "question_type": "",
                    "human_review_status": "pending",
                    "reviewer_notes": (
                        f"legacy_source_id_hint={source_hint}" if source_hint else ""
                    ),
                }
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data/evaluation/golden_retrieval.jsonl"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/evaluation/rag_golden_candidate_v1.jsonl"),
    )
    parser.add_argument(
        "--review-csv",
        type=Path,
        default=Path("data/evaluation/rag_golden_review_v1.csv"),
    )
    args = parser.parse_args()
    rows, _ = load_legacy_retrieval_cases(args.input)
    cases = [convert_case(row) for row in rows]
    write_candidates(cases, args.output)
    write_review_csv(cases, rows, args.review_csv)
    print(
        json.dumps(
            {
                "candidate_count": len(cases),
                "human_reviewed_count": 0,
                "followup_count": sum(case.evaluation.is_followup for case in cases),
                "output": str(args.output),
                "review_csv": str(args.review_csv),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
