"""Voice-to-text nền cho recording hỗn hợp sau khi cuộc họp kết thúc.

Đây là batch STT có chủ đích: recording đã được lưu trước, sau đó RQ mới chạy
PhoWhisper và ghi ``TranscriptSegment`` thuộc ``meeting_id``. Không tạo
``AudioJob`` và không khởi động pipeline tóm tắt.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

from sqlalchemy import delete, select

from src.db.models import Meeting, TranscriptSegment
from src.db.session import SessionLocal
from src.services.stt_modal import transcribe_file_modal

logger = logging.getLogger(__name__)


def _nhan_theo_moc(
    nhan_cu: list[tuple[int, int, str | None, uuid.UUID | None]],
    start_ms: int,
    end_ms: int,
) -> tuple[str | None, uuid.UUID | None]:
    """Nhãn người nói cho một đoạn mới, lấy từ đoạn cũ CHỒNG LẤN NHIỀU NHẤT về thời gian.

    Hai lần cắt đoạn (lúc họp và lúc chốt) không trùng ranh giới nhau, nên không thể so
    khớp chính xác. Chọn theo độ chồng lấn lớn nhất: đoạn mới nằm gọn trong lượt nói của ai
    thì nhận tên người đó.

    Trả `(None, None)` khi không đoạn cũ nào chồng lấn — thà để trống còn hơn gán bừa tên
    người không nói câu đó.
    """
    tot_nhat = 0
    ket_qua: tuple[str | None, uuid.UUID | None] = (None, None)
    for cu_start, cu_end, nhan, nguoi in nhan_cu:
        chong = min(end_ms, cu_end) - max(start_ms, cu_start)
        if chong > tot_nhat:
            tot_nhat = chong
            ket_qua = (nhan, nguoi)
    return ket_qua


def _segments_from_words(words: list) -> list[tuple[int, int, str]]:
    """Gom word timestamps Modal thành các câu ngắn, dễ đọc trong transcript."""
    out: list[tuple[int, int, str]] = []
    current: list[str] = []
    start_ms = 0
    end_ms = 0

    for word in words:
        text = word.text.strip()
        if not text:
            continue
        if not current:
            start_ms = max(0, int(round(word.start * 1000)))
        current.append(text)
        end_ms = max(start_ms, int(round(word.end * 1000)))
        joined = " ".join(current)
        boundary = text.endswith((".", "!", "?", "…"))
        if boundary or end_ms - start_ms >= 12_000 or len(joined) >= 240:
            out.append((start_ms, end_ms, joined))
            current = []

    if current:
        out.append((start_ms, end_ms, " ".join(current)))
    return out


def transcribe_ended_meeting(meeting_id: uuid.UUID) -> None:
    """Chạy trong RQ worker; ghi đè transcript batch cũ của meeting nếu có."""
    with SessionLocal() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            logger.warning("Skip STT: meeting %s no longer exists", meeting_id)
            return

        recording_path = Path(meeting.recording_object_key or "")
        if not recording_path.is_file() and meeting.recording_object_key:
            from src.security.recording_store import download_to_local, r2_key_mix

            download_to_local(r2_key_mix(meeting_id), recording_path)
        if not recording_path.is_file():
            meeting.progress_stage = "Không tìm thấy bản ghi để voice-to-text"
            meeting.progress_pct = None
            db.commit()
            raise FileNotFoundError(f"Meeting recording is unavailable: {meeting_id}")

        meeting.progress_stage = "Đang kết nối PhoWhisper trên Modal GPU"
        meeting.progress_pct = 1
        db.commit()

        last_pct = -1

        def update_progress(pct: int) -> None:
            nonlocal last_pct
            pct = max(1, min(99, int(pct)))
            if pct == last_pct:
                return
            last_pct = pct
            meeting.progress_stage = "PhoWhisper Modal đang chuyển giọng nói thành văn bản"
            meeting.progress_pct = pct
            db.commit()

        try:
            words, _full_text, _duration_s, _metrics = transcribe_file_modal(
                recording_path,
                on_progress=update_progress,
            )
        except Exception:
            meeting.progress_stage = "Voice-to-text Modal thất bại; bản ghi vẫn được giữ lại"
            meeting.progress_pct = None
            db.commit()
            logger.exception("Meeting end STT failed meeting=%s", meeting_id)
            raise

        # Bước này chạy trên BẢN GHI TRỘN CHUNG nên tự nó không biết ai đang nói. Nhưng
        # transcript trực tiếp (ghi lúc họp, mỗi người một track) ĐÃ biết — nên giữ lại nhãn
        # đó theo mốc thời gian thay vì xoá sạch rồi ghi NULL.
        #
        # Không giữ thì mọi biên bản họp online mất hết danh tính: đo trên production có 47
        # đoạn `speaker_label = NULL` đến từ chính chỗ này.
        nhan_cu = [
            (row.start_ms, row.end_ms, row.speaker_label, row.speaker_user_id)
            for row in db.execute(
                select(
                    TranscriptSegment.start_ms,
                    TranscriptSegment.end_ms,
                    TranscriptSegment.speaker_label,
                    TranscriptSegment.speaker_user_id,
                )
                .where(
                    TranscriptSegment.meeting_id == meeting_id,
                    TranscriptSegment.speaker_label.isnot(None),
                )
                .order_by(TranscriptSegment.start_ms)
            )
        ]

        db.execute(delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id))
        segments = _segments_from_words(words)
        for start_ms, end_ms, text in segments:
            nhan, nguoi = _nhan_theo_moc(nhan_cu, start_ms, end_ms)
            db.add(
                TranscriptSegment(
                    job_id=None,
                    meeting_id=meeting_id,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text_raw=text,
                    text_cleaned=None,
                    speaker_label=nhan,
                    speaker_user_id=nguoi,
                )
            )

        meeting.progress_stage = "Voice-to-text hoàn tất"
        meeting.progress_pct = 100
        db.commit()
        logger.info("Meeting end Modal STT complete meeting=%s segments=%s", meeting_id, len(segments))
