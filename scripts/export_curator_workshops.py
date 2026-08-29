"""Export the fixed Curator workshop dataset using SELECT-only database access.

Run from the repository root:

    python scripts/export_curator_workshops.py

The exporter deliberately preserves ``text_raw`` and ``text_cleaned`` exactly as
stored. It does not run Curator, call an LLM, or fall back from cleaned to raw.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.db.models.audio import AudioJob, TranscriptSegment  # noqa: E402
from src.db.session import SessionLocal  # noqa: E402


JOB_IDS = (
    "317c3675-8a87-42be-8b9c-513f9ad3530a",
    "c61766f6-4b23-4784-a8c8-5b0881cfcbe1",
    "1bff1edc-2d31-4ebc-a2df-e340ffea660c",
    "178b2e81-53f0-496c-b3ea-ec189c09bd4b",
    "bc9632d8-d0c8-4c03-9404-bfba43b45994",
    "536cee95-011f-4fae-8310-09276c987e25",
    "c406c935-1be8-424d-b091-dd884378a264",
    "97ab3777-560c-47bc-a7ae-de4e819dcfbd",
    "b374f2d2-b1cc-4662-9c13-193ed43a6f66",
    "3734e973-9f1c-4b52-a3a6-0c7f0a80828d",
)
OUTPUT_DIR = REPO_ROOT / "curator_finetune" / "data" / "workshop_export"


def _enable_database_read_only(db: Session) -> None:
    """Make PostgreSQL enforce SELECT-only access for this transaction."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET TRANSACTION READ ONLY"))


def _serialize_segment(row: TranscriptSegment, number: int) -> dict[str, Any]:
    return {
        "segment_db_id": str(row.id),
        "segment_id": f"S{number}",
        "start_ms": row.start_ms,
        "end_ms": row.end_ms,
        "speaker_label": row.speaker_label,
        "speaker_user_id": str(row.speaker_user_id) if row.speaker_user_id else None,
        "confidence": row.confidence,
        "needs_review": row.needs_review,
        # These values must remain byte-for-byte equivalent after JSON decoding.
        "text_raw": row.text_raw,
        "deepseek_cleaned": row.text_cleaned,
    }


def _validate_segments(job_id: str, segments: list[dict[str, Any]]) -> None:
    if any(segment["text_raw"] is None for segment in segments):
        missing = [segment["segment_db_id"] for segment in segments if segment["text_raw"] is None]
        raise ValueError(f"Job {job_id} has segments without text_raw: {missing}")

    starts = [segment["start_ms"] for segment in segments]
    if starts != sorted(starts):
        raise ValueError(f"Job {job_id} is not ordered by start_ms")

    expected_ids = [f"S{i}" for i in range(1, len(segments) + 1)]
    actual_ids = [segment["segment_id"] for segment in segments]
    if actual_ids != expected_ids:
        raise ValueError(f"Job {job_id} does not have a continuous S1...Sn sequence")

    database_ids = [segment["segment_db_id"] for segment in segments]
    if len(database_ids) != len(set(database_ids)):
        raise ValueError(f"Job {job_id} contains duplicate segment_db_id values")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _verify_written_file(path: Path, expected: dict[str, Any]) -> None:
    actual = json.loads(path.read_text(encoding="utf-8"))
    if actual != expected:
        raise ValueError(f"Serialized data changed while writing {path}")


def export_workshops() -> dict[str, Any]:
    if len(JOB_IDS) != 10 or len(set(JOB_IDS)) != 10:
        raise ValueError("JOB_IDS must contain exactly 10 unique audio job IDs")

    requested = [UUID(value) for value in JOB_IDS]
    job_entries: list[dict[str, Any]] = []
    output_payloads: list[tuple[Path, dict[str, Any]]] = []
    total_segments = 0
    total_cleaned = 0
    found_jobs = 0

    with SessionLocal() as db:
        try:
            _enable_database_read_only(db)
            jobs = db.scalars(select(AudioJob).where(AudioJob.id.in_(requested))).all()
            jobs_by_id = {str(job.id): job for job in jobs}

            for job_id in JOB_IDS:
                job = jobs_by_id.get(job_id)
                if job is None:
                    job_entries.append(
                        {
                            "audio_job_id": job_id,
                            "status": "missing",
                            "segment_count": 0,
                            "cleaned_count": 0,
                            "raw_only_count": 0,
                            "output_file": None,
                        }
                    )
                    continue

                found_jobs += 1
                rows = db.scalars(
                    select(TranscriptSegment)
                    .where(TranscriptSegment.job_id == job.id)
                    .order_by(TranscriptSegment.start_ms, TranscriptSegment.id)
                ).all()
                segments = [_serialize_segment(row, i) for i, row in enumerate(rows, start=1)]
                _validate_segments(job_id, segments)

                cleaned_count = sum(segment["deepseek_cleaned"] is not None for segment in segments)
                raw_only_count = len(segments) - cleaned_count
                output_name = f"{job_id}.json"
                status = "found" if segments else "no_transcript"
                payload = {
                    "audio_job_id": job_id,
                    "title": job.title,
                    "segment_count": len(segments),
                    "segments": segments,
                }

                if segments:
                    output_payloads.append((OUTPUT_DIR / output_name, payload))
                total_segments += len(segments)
                total_cleaned += cleaned_count
                job_entries.append(
                    {
                        "audio_job_id": job_id,
                        "status": status,
                        "segment_count": len(segments),
                        "cleaned_count": cleaned_count,
                        "raw_only_count": raw_only_count,
                        "output_file": output_name if segments else None,
                    }
                )
        finally:
            # End the read-only transaction explicitly; this script never commits.
            db.rollback()

    manifest = {
        "requested_jobs": len(JOB_IDS),
        "found_jobs": found_jobs,
        "total_segments": total_segments,
        "segments_with_deepseek_cleaned": total_cleaned,
        "segments_without_deepseek_cleaned": total_segments - total_cleaned,
        "jobs": job_entries,
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for path, payload in output_payloads:
        _write_json(path, payload)
        _verify_written_file(path, payload)
    _write_json(OUTPUT_DIR / "manifest.json", manifest)
    _verify_written_file(OUTPUT_DIR / "manifest.json", manifest)
    return manifest


def main() -> int:
    manifest = export_workshops()
    missing = [job["audio_job_id"] for job in manifest["jobs"] if job["status"] == "missing"]
    no_transcript = [job["audio_job_id"] for job in manifest["jobs"] if job["status"] == "no_transcript"]

    print("Curator workshop export\n")
    print(f"Jobs requested : {manifest['requested_jobs']}")
    print(f"Jobs found     : {manifest['found_jobs']}")
    print(f"Total segments : {manifest['total_segments']}")
    print(f"Cleaned        : {manifest['segments_with_deepseek_cleaned']}")
    print(f"Raw only       : {manifest['segments_without_deepseek_cleaned']}")
    if missing:
        print(f"Missing jobs   : {', '.join(missing)}")
    if no_transcript:
        print(f"No transcript  : {', '.join(no_transcript)}")
    print("\nOutput:")
    print("Finetune/_shared/corpus/workshop_export/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
