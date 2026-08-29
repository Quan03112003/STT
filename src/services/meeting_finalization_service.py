"""Durable RQ orchestration for work that must never block End Meeting."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select

from src.agents.formatting import Segment
from src.agents.nodes.curator import curate_segments_sync
from src.db.models import TEXT_CLEANED_BY_CURATOR, Meeting, TranscriptSegment
from src.db.session import SessionLocal
from src.services import meeting_stream_service
from src.services.meeting_end_transcription_service import transcribe_ended_meeting

logger = logging.getLogger(__name__)


def _curate_meeting_transcript(meeting_id: uuid.UUID) -> None:
    """Curator NỀN, chạy SAU KHI transcript canonical đã persist — không chờ user bấm
    "Tóm tắt bằng AI" (§18). Ghi `text_cleaned`; không bao giờ động tới `text_raw`.

    Bọc kỹ theo đúng bất biến §19: `text_raw` đã persist xong TRƯỚC lời gọi này (nằm ở
    caller). Curator lỗi/timeout chỉ khiến `text_cleaned` giữ nguyên None — KHÔNG được
    biến một lần transcribe thành công thành một cuộc họp lỗi.
    """
    with SessionLocal() as db:
        rows = db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting_id)
            .order_by(TranscriptSegment.start_ms)
        ).all()
        if not rows:
            return

        row_by_code = {f"S{i}": row for i, row in enumerate(rows)}
        segments = [
            Segment(
                id=code,
                start_ms=row.start_ms,
                end_ms=row.end_ms,
                text_raw=row.text_raw,
                speaker_label=row.speaker_label,
                # Router Risk Assessor nhận confidence làm đầu vào (đúng như lúc train),
                # còn `words` giữ mốc thời gian từng từ để UI tô/nghe đúng chỗ.
                confidence=row.confidence,
                words=row.words,
            )
            for code, row in row_by_code.items()
        ]

        try:
            curate_segments_sync(
                segments, nguon={"source_type": "meeting", "source_id": str(meeting_id)}
            )
        except Exception:
            logger.exception(
                "Curator nền thất bại meeting=%s; text_raw vẫn còn nguyên vẹn", meeting_id
            )
            return

        for segment in segments:
            row = row_by_code[segment.id]
            if segment.curator_status == "preserved":
                continue  # bản đã chốt (Curator lần trước / người dùng sửa tay) — không đụng
            row.text_cleaned = (segment.text_cleaned or segment.text_raw or "").strip() or None
            # Đóng dấu "curator" cho MỌI đoạn đã thật sự qua DeepSeek, kể cả khi nó không
            # sửa được gì — bản sạch giống hệt bản thô là tín hiệu ĐỎ "rủi ro chưa xử lý",
            # không phải tín hiệu "chưa xét tới". Đoạn dưới ngưỡng router không bao giờ tới
            # đây với status này nên không bị gắn nhãn oan.
            if row.text_cleaned and segment.curator_status in ("cleaned", "raw_fallback"):
                row.text_cleaned_by = TEXT_CLEANED_BY_CURATOR
        db.commit()
        logger.info("Curator nền hoàn tất meeting=%s segments=%d", meeting_id, len(rows))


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

        _set_progress(meeting_id, "curating", 92)
        try:
            _curate_meeting_transcript(meeting_id)
        except Exception:
            # Lớp phòng thủ thứ hai — `_curate_meeting_transcript` đã tự bọc lỗi Curator ở
            # trong, đây chỉ chặn sự cố hạ tầng (DB session...) khỏi làm hỏng finalize.
            logger.exception("Curator nền gặp lỗi hạ tầng meeting=%s; bỏ qua", meeting_id)

        _set_progress(meeting_id, "transcript_ready", 100)
        logger.info("Meeting finalization complete meeting=%s", meeting_id)
    except Exception:
        _set_progress(meeting_id, "failed_finalization", None)
        logger.exception("Meeting finalization failed meeting=%s", meeting_id)
        raise
