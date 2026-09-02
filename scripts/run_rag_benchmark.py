"""Run the canonical end-to-end RAG benchmark. Paid RAGAS is OFF unless explicitly enabled."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from src.config import get_settings
from src.db.session import SessionLocal
from src.evaluation.rag_benchmark import (
    VARIANTS,
    RagBenchmarkExecutor,
    aggregate_result_file,
    append_result,
    corpus_checksum,
    current_git_commit,
    load_completed_keys,
    load_latest_results,
    load_metric_checkpoints,
    run_case_with_retry,
    sha256_file,
)
from src.evaluation.rag_golden import RagGoldenError, load_rag_golden_jsonl
from src.evaluation.ragas_gemini import (
    RAGAS_IMPLEMENTED_METRICS,
    RAGAS_METRIC_KEYS,
    RESUMABLE_EXTERNAL_QUOTA_BLOCKER,
    GeminiKeyPool,
)


def _freeze_manifest(path: Path, manifest: dict) -> None:
    """Refuse to resume into a result stream created with another frozen configuration."""

    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        comparable = ("dataset_sha256", "corpus_checksum", "git_commit", "variants", "ragas_enabled", "models")
        mismatched = [key for key in comparable if existing.get(key) != manifest.get(key)]
        if mismatched:
            raise RuntimeError(
                "run manifest mismatch; choose a new output directory: " + ", ".join(mismatched)
            )
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def run(args: argparse.Namespace) -> int:
    try:
        cases = load_rag_golden_jsonl(args.gold, require_human_gold=True)
    except RagGoldenError as exc:
        print(f"BLOCKED / INVALID_RAG_GOLDEN: {exc}")
        return 2
    if args.max_cases is not None:
        cases = cases[: args.max_cases]

    unknown = [name for name in args.variants if name not in VARIANTS]
    if unknown:
        print("Unknown variants:", ", ".join(unknown))
        return 2
    variants = [VARIANTS[name] for name in args.variants]
    completed = load_completed_keys(args.results) if args.resume else set()
    latest = load_latest_results(args.results) if args.resume else {}
    events_path = args.events or args.manifest.parent / "run_events.jsonl"
    checkpoints_path = args.ragas_checkpoints or args.manifest.parent / "ragas_checkpoints.jsonl"

    db = SessionLocal()
    try:
        existing_manifest = (
            json.loads(args.manifest.read_text(encoding="utf-8"))
            if args.resume and args.manifest.exists()
            else None
        )
        manifest = {
            "schema_version": "rag_benchmark_run_v1",
            "dataset_path": str(args.gold),
            "dataset_sha256": sha256_file(args.gold),
            "corpus_checksum": (
                existing_manifest["corpus_checksum"]
                if existing_manifest
                else corpus_checksum(db, cases)
            ),
            "git_commit": current_git_commit(Path(__file__).resolve().parents[1]),
            "variants": [variant.__dict__ for variant in variants],
            "ragas_enabled": args.enable_ragas,
            "models": {
                "answer_provider": get_settings().llm_provider,
                "answer_model": get_settings().model_name,
                "rewrite_backend": get_settings().query_rewriter_backend,
                "embedding_backend": get_settings().embedding_backend,
                "judge_provider": "google" if args.enable_ragas else None,
                "judge_model": (
                    os.getenv("EVALUATION_GEMINI_MODEL", "gemini-2.0-flash")
                    if args.enable_ragas
                    else None
                ),
                "judge_metrics": list(RAGAS_IMPLEMENTED_METRICS) if args.enable_ragas else [],
                "judge_max_tokens": (
                    int(os.getenv("EVALUATION_GEMINI_MAX_TOKENS", "8192"))
                    if args.enable_ragas
                    else None
                ),
            },
        }
        manifest["run_id"] = hashlib.sha256(
            json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:20]
        _freeze_manifest(args.manifest, manifest)

        key_pool = GeminiKeyPool.from_environment() if args.enable_ragas else None
        metric_checkpoints = (
            load_metric_checkpoints(checkpoints_path, run_id=manifest["run_id"])
            if args.resume
            else {}
        )

        def record_ragas_event(event: dict) -> None:
            append_result(
                events_path,
                {
                    **event,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "run_id": manifest["run_id"],
                },
            )

        executor = RagBenchmarkExecutor(
            db,
            enable_ragas=args.enable_ragas,
            gemini_key_pool=key_pool,
            ragas_event_callback=record_ragas_event,
        )
        resumable_rows = [
            row
            for row in latest.values()
            if row.get("metrics", {}).get("ragas", {}).get("status")
            == RESUMABLE_EXTERNAL_QUOTA_BLOCKER
        ]
        if args.resume and resumable_rows:
            append_result(
                events_path,
                {
                    "event": "resumed_after_quota_or_key_rotation",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "run_id": manifest["run_id"],
                    "pending_case_variant_count": len(resumable_rows),
                    "gemini_keys_discovered": key_pool.total_keys if key_pool else 0,
                },
            )
        judge_calls_paused = False
        last_completed: tuple[str, str] | None = None
        last_metric_checkpoint: tuple[str, str, str] | None = None
        for case in cases:
            for variant in variants:
                key = (case.case_id, variant.name)
                if key in completed:
                    last_completed = key
                    continue
                try:
                    previous = latest.get(key)
                    completed_ragas_metrics = dict(metric_checkpoints.get(key, {}))
                    if previous:
                        completed_ragas_metrics.update(
                            previous.get("metrics", {}).get("ragas", {}).get("metrics") or {}
                        )

                    def checkpoint_metric(
                        metric_key: str,
                        value: float,
                        _metrics: dict[str, float],
                        *,
                        case_id: str = case.case_id,
                        variant_name: str = variant.name,
                    ) -> None:
                        nonlocal last_metric_checkpoint
                        append_result(
                            checkpoints_path,
                            {
                                "schema_version": "ragas_metric_checkpoint_v1",
                                "status": "success",
                                "run_id": manifest["run_id"],
                                "case_id": case_id,
                                "variant": variant_name,
                                "metric": metric_key,
                                "value": value,
                                "judge_model": manifest["models"]["judge_model"],
                                "dataset_sha256": manifest["dataset_sha256"],
                                "corpus_checksum": manifest["corpus_checksum"],
                                "timestamp": datetime.now(UTC).isoformat(),
                            },
                        )
                        metric_checkpoints.setdefault((case_id, variant_name), {})[
                            metric_key
                        ] = value
                        last_metric_checkpoint = (case_id, variant_name, metric_key)

                    previous_ragas_status = (
                        previous.get("metrics", {}).get("ragas", {}).get("status")
                        if previous
                        else None
                    )
                    if previous and previous_ragas_status in {
                        RESUMABLE_EXTERNAL_QUOTA_BLOCKER,
                        "error",
                    }:
                        record = await executor.resume_judge(
                            case,
                            previous,
                            quota_calls_paused=judge_calls_paused,
                            completed_ragas_metrics=completed_ragas_metrics,
                            ragas_checkpoint=checkpoint_metric,
                        )
                        attempts = 1
                    else:
                        record, attempts = await run_case_with_retry(
                            executor,
                            case,
                            variant,
                            max_attempts=args.case_max_attempts,
                            base_delay_seconds=args.case_retry_base_seconds,
                            completed_ragas_metrics=completed_ragas_metrics,
                            quota_calls_paused=judge_calls_paused,
                            ragas_checkpoint=checkpoint_metric,
                        )
                    record["case_attempts"] = attempts
                except Exception as exc:
                    record = {
                        "status": "error",
                        "case_id": case.case_id,
                        "variant": variant.name,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "case_attempts": args.case_max_attempts,
                        "failure_labels": [],
                    }
                record["run_id"] = manifest["run_id"]
                record["git_commit"] = manifest["git_commit"]
                record["dataset_sha256"] = manifest["dataset_sha256"]
                record["corpus_checksum"] = manifest["corpus_checksum"]
                append_result(args.results, record)
                latest[key] = record
                ragas = record.get("metrics", {}).get("ragas", {})
                if ragas.get("status") == RESUMABLE_EXTERNAL_QUOTA_BLOCKER:
                    if not judge_calls_paused and ragas.get("failed_metric"):
                        append_result(
                            events_path,
                            {
                                "event": RESUMABLE_EXTERNAL_QUOTA_BLOCKER,
                                "timestamp": datetime.now(UTC).isoformat(),
                                "run_id": manifest["run_id"],
                                "last_completed_case_id": last_completed[0] if last_completed else None,
                                "last_completed_variant": last_completed[1] if last_completed else None,
                                "failed_case_id": case.case_id,
                                "failed_variant": variant.name,
                                "failed_metric": ragas.get("failed_metric"),
                                "last_completed_metric": ragas.get("last_completed_metric"),
                            },
                        )
                    judge_calls_paused = True
                elif record.get("status") == "ok":
                    last_completed = key

        expected_metric_keys = tuple(RAGAS_METRIC_KEYS.values())
        completed_metric_calls: set[tuple[str, str, str]] = set()
        for (case_id, variant_name), values in metric_checkpoints.items():
            completed_metric_calls.update(
                (case_id, variant_name, metric_key)
                for metric_key in values
                if metric_key in expected_metric_keys
            )
        for (case_id, variant_name), row in latest.items():
            values = row.get("metrics", {}).get("ragas", {}).get("metrics") or {}
            completed_metric_calls.update(
                (case_id, variant_name, metric_key)
                for metric_key in values
                if metric_key in expected_metric_keys
            )
        pending_metric_calls = [
            (case.case_id, variant.name, metric_key)
            for case in cases
            for variant in variants
            for metric_key in expected_metric_keys
            if (case.case_id, variant.name, metric_key) not in completed_metric_calls
        ]
        ragas_status = (
            "COMPLETE"
            if not pending_metric_calls
            else (
                RESUMABLE_EXTERNAL_QUOTA_BLOCKER
                if key_pool and key_pool.all_unavailable
                else "INCOMPLETE"
            )
        )
        ragas_progress = {
            "status": ragas_status,
            **(key_pool.summary() if key_pool else {
                "total_keys": 0,
                "used_count": 0,
                "exhausted_count": 0,
                "invalid_count": 0,
            }),
            "completed_metric_calls": len(completed_metric_calls),
            "remaining_metric_calls": len(pending_metric_calls),
            "last_completed": (
                {
                    "case_id": last_metric_checkpoint[0],
                    "variant": last_metric_checkpoint[1],
                    "metric": last_metric_checkpoint[2],
                }
                if last_metric_checkpoint
                else None
            ),
            "next_pending": (
                {
                    "case_id": pending_metric_calls[0][0],
                    "variant": pending_metric_calls[0][1],
                    "metric": pending_metric_calls[0][2],
                }
                if pending_metric_calls
                else None
            ),
        }
        record_ragas_event({"event": "ragas_run_summary", **ragas_progress})
    finally:
        db.close()

    report = aggregate_result_file(args.results)
    report["ragas_progress"] = ragas_progress
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--results", type=Path, default=Path("eval/results/rag_benchmark/results.jsonl"))
    parser.add_argument("--manifest", type=Path, default=Path("eval/results/rag_benchmark/run_manifest.json"))
    parser.add_argument("--report", type=Path, default=Path("eval/results/rag_benchmark/report.json"))
    parser.add_argument("--events", type=Path)
    parser.add_argument("--ragas-checkpoints", type=Path)
    parser.add_argument("--variants", nargs="+", default=list(VARIANTS))
    parser.add_argument("--enable-ragas", action="store_true", help="Explicitly allow paid Gemini/RAGAS calls")
    parser.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--max-cases", type=int)
    parser.add_argument("--case-max-attempts", type=int, default=1)
    parser.add_argument("--case-retry-base-seconds", type=float, default=1.0)
    args = parser.parse_args()
    load_dotenv()
    if not os.getenv("DATABASE_URL"):
        print("BLOCKED: DATABASE_URL is required for production retrieval")
        return 2
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
