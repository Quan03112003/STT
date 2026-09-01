"""Live STT theo cửa sổ PCM cho Meeting; Modal xử lý ngay trong lúc họp."""

from __future__ import annotations

import logging
import tempfile
import time
import uuid
import wave
from pathlib import Path

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.core.exceptions import BadRequestError, ForbiddenError
from src.db.enums import MeetingStatus
from src.db.models import Meeting, TranscriptSegment, User
from src.services.meeting_end_transcription_service import _segments_from_words
from src.services.stt_modal import transcribe_file_modal

logger = logging.getLogger(__name__)


def has_live_transcript(db: Session, meeting_id: uuid.UUID) -> bool:
    return bool(db.scalar(select(TranscriptSegment.id).where(TranscriptSegment.meeting_id == meeting_id).limit(1)))


def validate_live_transcription_upload(db: Session, user: User, meeting_id: uuid.UUID) -> None:
    """Xác thực ở request thread trước/sau khi gọi GPU."""
    meeting = db.get(Meeting, meeting_id)
    if meeting is None or meeting.status != MeetingStatus.LIVE:
        raise BadRequestError("Cuộc họp không còn ở trạng thái đang diễn ra")
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng được gửi audio live của phòng")


def transcribe_pcm_audio_window(*, sample_rate: int, pcm_bytes: bytes) -> list[tuple[int, int, str]]:
    """Nhận float32 mono PCM và gọi Modal; an toàn khi chạy trong worker thread."""
    if not 8_000 <= sample_rate <= 96_000:
        raise BadRequestError("Metadata audio live không hợp lệ")

    pcm = np.frombuffer(pcm_bytes, dtype=np.float32)
    if pcm.size < sample_rate:  # bỏ cửa sổ < 1 giây
        return []
    pcm = np.nan_to_num(pcm, nan=0.0, posinf=0.0, neginf=0.0).clip(-1, 1)

    audio_duration_s = pcm.size / sample_rate
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes((pcm * 32767).astype("<i2").tobytes())
        started = time.perf_counter()
        words, _text, _duration, metrics = transcribe_file_modal(path, skip_context_probe=True)
    finally:
        path.unlink(missing_ok=True)

    elapsed_s = time.perf_counter() - started
    logger.info(
        "Live STT window: audio=%.1fs total=%.1fs gpu=%.1fs network_wait=%.1fs",
        audio_duration_s,
        elapsed_s,
        float(metrics.get("t_gpu_s") or 0),
        float(metrics.get("t_mang_va_cho_s") or 0),
    )
    return _segments_from_words(words)


def persist_live_pcm_window(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    *,
    sequence: int,
    start_ms: int,
    segments: list[tuple[int, int, str]],
) -> int:
    """Ghi đè idempotent window PCM trong request thread."""
    if sequence < 0 or start_ms < 0:
        raise BadRequestError("Metadata audio live không hợp lệ")
    validate_live_transcription_upload(db, user, meeting_id)
    meeting = db.get(Meeting, meeting_id)
    assert meeting is not None
    db.execute(
        delete(TranscriptSegment).where(
            TranscriptSegment.meeting_id == meeting_id,
            TranscriptSegment.chunk_index == sequence,
        )
    )
    # Họp ONLINE: mỗi người một track riêng, nên `user` ở đây CHÍNH LÀ người đang nói —
    # không cần diarization đoán. Trước đây ghi cứng "Người nói" nên biên bản mất hết danh
    # tính dù hệ thống biết thừa (đo trên production: 43 đoạn "Người nói" + 47 đoạn NULL).
    #
    # Lùi dần: tên đầy đủ -> phần trước @ của email -> "Người nói". Không để rỗng, vì chuỗi
    # rỗng hiển thị y như không có nhãn mà lại không rơi vào nhánh dự phòng nào.
    ten_nguoi_noi = (user.full_name or "").strip() or (user.email or "").split("@")[0] or "Người nói"
    for local_start, local_end, text in segments:
        db.add(
            TranscriptSegment(
                job_id=None,
                meeting_id=meeting_id,
                chunk_index=sequence,
                start_ms=start_ms + local_start,
                end_ms=start_ms + local_end,
                text_raw=text,
                text_cleaned=None,
                speaker_label=ten_nguoi_noi,
                speaker_user_id=user.id,
            )
        )
    meeting.progress_stage = "Đang nhận dạng giọng nói trực tiếp (Modal)"
    meeting.progress_pct = None
    db.commit()
    return len(segments)


def transcribe_pcm_window(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    *,
    sequence: int,
    start_ms: int,
    sample_rate: int,
    pcm_bytes: bytes,
) -> int:
    """Bản đồng bộ cho worker/test; API async dùng hai bước tách riêng ở trên."""
    validate_live_transcription_upload(db, user, meeting_id)
    segments = transcribe_pcm_audio_window(sample_rate=sample_rate, pcm_bytes=pcm_bytes)
    return persist_live_pcm_window(
        db, user, meeting_id, sequence=sequence, start_ms=start_ms, segments=segments
    )
