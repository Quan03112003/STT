"""Durable RQ orchestration for work that must never block End Meeting."""

from __future__ import annotations

import logging
import uuid

from src.db.models import Meeting
from src.db.session import SessionLocal
from src.services import meeting_stream_service
from src.services.meeting_end_transcription_service import transcribe_ended_meeting

logger = logging.getLogger(__name__)


def _set_progress(meeting_id: uuid.UUID, stage: str, pct: int | None) -> None:
    with SessionLocal() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            return
        meeting.progress_stage = stage
        meeting.progress_pct = pct
        db.commit()


def finalize_meeting_job(meeting_id: uuid.UUID, expected_segments: int | None = None) -> None:
    """Finalize recording and transcript in RQ with retry-safe stage checkpoints."""
    try:
        _set_progress(meeting_id, "finalizing_recording", 10)
        with SessionLocal() as db:
            meeting = db.get(Meeting, meeting_id)
            if meeting is None:
                logger.warning("Skip finalization: meeting %s no longer exists", meeting_id)
                return

            if expected_segments is not None and expected_segments > 0:
                result = meeting_stream_service.finalize_recording_segments(
                    db,
                    meeting_id,
                    expected_segments=expected_segments,
                )
                if not result.get("merged") and not meeting.recording_object_key:
                    reason = str(result.get("reason") or "recording_finalize_failed")
                    raise RuntimeError(f"Recording finalization failed: {reason}")

        _set_progress(meeting_id, "draining_stream", 35)
        with SessionLocal() as db:
            try:
                if meeting_stream_service.meeting_has_stream_activity(db, meeting_id):
                    meeting_stream_service.drain_meeting_stream(db, meeting_id)
            except Exception:
                logger.exception("Streaming barrier failed meeting=%s; batch fallback will be used", meeting_id)

        with SessionLocal() as db:
            meeting = db.get(Meeting, meeting_id)
            has_recording = bool(meeting and meeting.recording_object_key)

        if not has_recording:
            raise RuntimeError("No durable recording is available for canonical transcription")

        # Live text is UX-only. Prefer the quality PhoWhisper batches accumulated
        # from durable recording prefixes; only the uncovered tail is submitted at
        # End. Any integrity or provider failure falls back to the proven full-file
        # path and is logged explicitly.
        _set_progress(meeting_id, "transcribing", 45)
        canonical_result: dict[str, object] = {"enabled": False, "promoted": False}
        canonical_error: str | None = None
        try:
            from src.services.meeting_canonical_batch_service import (
                finalize_incremental_canonical,
            )

            canonical_result = finalize_incremental_canonical(meeting_id)
        except Exception as exc:
            canonical_error = f"{type(exc).__name__}: {exc}"
            logger.exception(
                "canonical_incremental_failed meeting=%s fallback=full_file reason=%s",
                meeting_id,
                canonical_error,
            )

        if not canonical_result.get("promoted"):
            fallback_reason = canonical_error or (
                "feature_disabled"
                if not canonical_result.get("enabled")
                else f"integrity:{canonical_result.get('integrity')}"
            )
            logger.warning(
                "canonical_full_file_fallback meeting=%s reason=%s",
                meeting_id,
                fallback_reason,
            )
            transcribe_ended_meeting(meeting_id)
        else:
            logger.info(
                "canonical_full_file_rerun_skipped meeting=%s batches=%s",
                meeting_id,
                canonical_result.get("metrics"),
            )

        _set_progress(meeting_id, "transcript_ready", 100)
        logger.info("Meeting finalization complete meeting=%s", meeting_id)
    except Exception:
        _set_progress(meeting_id, "failed_finalization", None)
        logger.exception("Meeting finalization failed meeting=%s", meeting_id)
        raise
