"""Durable RQ orchestration for work that must never block End Meeting."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import exists, select

from src.db.models import Meeting, TranscriptSegment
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
        stream_finalized = False
        with SessionLocal() as db:
            try:
                if meeting_stream_service.meeting_has_stream_activity(db, meeting_id):
                    meeting_stream_service.finalize_meeting_stream_barrier(db, meeting_id)
                    stream_finalized = True
            except Exception:
                logger.exception("Streaming barrier failed meeting=%s; batch fallback will be used", meeting_id)

        with SessionLocal() as db:
            has_transcript = bool(
                db.scalar(select(exists().where(TranscriptSegment.meeting_id == meeting_id)))
            )
            meeting = db.get(Meeting, meeting_id)
            has_recording = bool(meeting and meeting.recording_object_key)

        if not has_transcript and has_recording:
            _set_progress(meeting_id, "transcribing", 45)
            transcribe_ended_meeting(meeting_id)
        elif not has_transcript and not stream_finalized:
            raise RuntimeError("No durable recording or streaming transcript is available")

        _set_progress(meeting_id, "transcript_ready", 100)
        logger.info("Meeting finalization complete meeting=%s", meeting_id)
    except Exception:
        _set_progress(meeting_id, "failed_finalization", None)
        logger.exception("Meeting finalization failed meeting=%s", meeting_id)
        raise
