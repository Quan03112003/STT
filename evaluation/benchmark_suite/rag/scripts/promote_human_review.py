#!/usr/bin/env python3
"""Promote only approved RAG review rows into the strict Human Golden contract."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from src.evaluation.rag_golden import RagGoldenCase


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_bool(value: str) -> bool:
    normalized = value.strip().casefold()
    if normalized not in {"true", "false"}:
        raise ValueError(f"invalid reviewed boolean: {value!r}")
    return normalized == "true"


def materialize_case(review: dict[str, str], candidate: dict[str, Any]) -> dict[str, Any]:
    approved_ids = set(json.loads(review["approved_evidence_source_ids"]))
    expected_fact_ids = {str(value) for value in json.loads(review["expected_fact_ids"])}
    evidence_by_id: dict[str, dict[str, Any]] = {}
    supports_by_id: dict[str, set[str]] = defaultdict(set)
    for fact_id, candidates in json.loads(review["evidence_candidates_json"]).items():
        for evidence in candidates:
            source_id = str(evidence["transcript_segment_id"])
            if source_id not in approved_ids:
                continue
            evidence_by_id.setdefault(source_id, evidence)
            supports_by_id[source_id].add(str(fact_id))
    missing_evidence = approved_ids - evidence_by_id.keys()
    if missing_evidence:
        raise ValueError(
            f"{review['case_id']}: approved evidence not found in candidates: {sorted(missing_evidence)}"
        )

    facts = list(candidate["gold"]["facts"])
    candidate_fact_ids = {str(fact["id"]) for fact in facts}
    if candidate_fact_ids != expected_fact_ids:
        raise ValueError(
            f"{review['case_id']}: expected_fact_ids do not match candidate fact snapshot"
        )

    evidence_rows = []
    for source_id in sorted(approved_ids):
        source = evidence_by_id[source_id]
        supports = sorted(supports_by_id[source_id] & expected_fact_ids)
        if not supports:
            raise ValueError(f"{review['case_id']}: evidence {source_id} supports no expected fact")
        evidence_rows.append(
            {
                "source_type": "transcript_segment",
                "source_id": source_id,
                "quote": source.get("quote"),
                "text_raw": source.get("text_raw"),
                "text_cleaned": source.get("text_cleaned"),
                "start_ms": source.get("start_ms"),
                "end_ms": source.get("end_ms"),
                "supports_fact_ids": supports,
            }
        )

    citation_rows = []
    for index, mapping in enumerate(
        json.loads(review["expected_claim_citation_mapping"]), start=1
    ):
        source_ids = [str(value) for value in mapping["evidence_source_ids"]]
        if not set(source_ids).issubset(approved_ids):
            raise ValueError(
                f"{review['case_id']}: claim mapping references unapproved evidence"
            )
        fact_ids = sorted(
            {
                fact_id
                for source_id in source_ids
                for fact_id in supports_by_id[source_id]
                if fact_id in expected_fact_ids
            }
        )
        if not fact_ids:
            raise ValueError(f"{review['case_id']}: claim mapping has no traceable fact")
        citation_rows.append(
            {
                "claim_key": f"claim_{index}",
                "claim": mapping["claim"],
                "fact_ids": fact_ids,
                "evidence_source_ids": source_ids,
            }
        )

    source_split = review["split"].strip()
    canonical_split = "validation" if source_split == "dev" else source_split
    payload = {
        **candidate,
        "evidence_tier": "human_gold",
        "reference_answer": review["approved_reference_answer"].strip(),
        "gold": {
            **candidate["gold"],
            "facts": facts,
            "evidence": evidence_rows,
            "expected_citations": citation_rows,
        },
        "evaluation": {
            **candidate["evaluation"],
            "question_type": review["approved_question_type"].strip(),
            "is_cross_segment": parse_bool(review["approved_is_cross_segment"]),
            "split": canonical_split,
            "human_reviewed": True,
        },
        "pending_annotation": [],
    }
    return RagGoldenCase.model_validate(payload).model_dump(mode="json")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-csv", type=Path, required=True)
    parser.add_argument("--source-archive", type=Path)
    parser.add_argument("--source-member")
    parser.add_argument("--candidate-jsonl", type=Path, required=True)
    parser.add_argument("--golden-jsonl", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--excluded-csv", type=Path, required=True)
    args = parser.parse_args()

    candidates = {
        row["case_id"]: row
        for row in (
            json.loads(line)
            for line in args.candidate_jsonl.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    with args.review_csv.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fieldnames = list(reader.fieldnames or [])
        review_rows = list(reader)
    approved = [row for row in review_rows if row["human_review_status"] == "approved"]
    excluded = [row for row in review_rows if row["human_review_status"] != "approved"]
    promoted = [materialize_case(row, candidates[row["case_id"]]) for row in approved]

    args.golden_jsonl.parent.mkdir(parents=True, exist_ok=True)
    args.golden_jsonl.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in promoted),
        encoding="utf-8",
    )
    with args.excluded_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(excluded)

    source_splits = Counter(row["split"] for row in approved)
    canonical_splits = Counter(row["evaluation"]["split"] for row in promoted)
    manifest = {
        "schema_version": "rag_human_golden_manifest_v1",
        "golden_path": str(args.golden_jsonl),
        "golden_sha256": sha256_file(args.golden_jsonl),
        "source_review_path": (
            f"{args.source_archive}::{args.source_member}"
            if args.source_archive and args.source_member
            else str(args.review_csv)
        ),
        "source_review_sha256": sha256_file(args.review_csv),
        "source_archive_sha256": (
            sha256_file(args.source_archive) if args.source_archive else None
        ),
        "candidate_path": str(args.candidate_jsonl),
        "candidate_sha256": sha256_file(args.candidate_jsonl),
        "approved_count": len(promoted),
        "excluded_count": len(excluded),
        "source_split_counts": dict(sorted(source_splits.items())),
        "canonical_split_counts": dict(sorted(canonical_splits.items())),
        "split_mapping": {"dev": "validation"},
        "human_review_status_required": "approved",
        "evidence_tier": "human_gold",
        "validator": {"model": "RagGoldenCase", "valid_count": len(promoted), "error_count": 0},
    }
    args.manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
