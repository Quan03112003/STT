#!/usr/bin/env python3
"""Aggregate completed RAG generation/citation rows even when RAGAS is quota-blocked."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from src.evaluation.rag_golden import load_rag_golden_jsonl


def mean(rows: list[dict[str, Any]], path: tuple[str, ...]) -> float | None:
    values: list[float] = []
    for row in rows:
        value: Any = row
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, int | float) and not isinstance(value, bool):
            values.append(float(value))
    return sum(values) / len(values) if values else None


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    retrieval_keys = (
        "hit_at_1",
        "hit_at_3",
        "hit_at_5",
        "hit_at_10",
        "recall_at_1",
        "recall_at_3",
        "recall_at_5",
        "recall_at_10",
        "mrr",
    )
    citation_keys = ("citation_precision", "citation_recall", "citation_coverage")
    ragas_ok = [row for row in rows if row["metrics"]["ragas"].get("status") == "ok"]
    citation_failures = [
        row
        for row in rows
        if any(
            float(row["metrics"]["citation"].get(key, 1.0)) < 1.0
            for key in citation_keys
        )
    ]
    return {
        "case_count": len(rows),
        "generation_completed": sum(bool(row.get("generated_answer")) for row in rows),
        "retrieval": {
            key: mean(rows, ("metrics", "retrieval", key)) for key in retrieval_keys
        },
        "citation": {
            **{
                key: mean(rows, ("metrics", "citation", key))
                for key in citation_keys
            },
            "citation_failure_rate": len(citation_failures) / len(rows) if rows else None,
            "unsupported_claim_rate": None,
        },
        "ragas": {
            "completed_case_count": len(ragas_ok),
            "faithfulness": mean(
                ragas_ok, ("metrics", "ragas", "metrics", "ragas_faithfulness")
            ),
            "answer_accuracy": mean(
                ragas_ok, ("metrics", "ragas", "metrics", "ragas_answer_accuracy")
            ),
            "status_counts": dict(
                Counter(row["metrics"]["ragas"].get("status") for row in rows)
            ),
        },
        "failure_label_counts": dict(
            Counter(label for row in rows for label in row.get("failure_labels", []))
        ),
        "latency_ms": {
            key: mean(rows, ("latency_ms", key))
            for key in ("rewrite", "retrieval", "rerank", "generation", "judge", "total")
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--golden", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in args.results.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            row = json.loads(raw)
            latest[(str(row["case_id"]), str(row["variant"]))] = row
    splits = {
        case.case_id: case.evaluation.split
        for case in load_rag_golden_jsonl(args.golden, require_human_gold=True)
    }
    rows = list(latest.values())
    test_rows = [row for row in rows if splits[row["case_id"]] == "test"]
    manifest_path = args.results.parent / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload = {
        "schema_version": "rag_benchmark_metrics_v1",
        "run_id": manifest["run_id"],
        "dataset_sha256": manifest["dataset_sha256"],
        "corpus_checksum": manifest["corpus_checksum"],
        "git_commit": manifest["git_commit"],
        "variant": "production_rewriter",
        "all_human_gold": summarize(rows),
        "test_only": summarize(test_rows),
        "status": (
            "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"
            if any(
                row["metrics"]["ragas"].get("status")
                == "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"
                for row in rows
            )
            else "COMPLETE"
        ),
    }
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
