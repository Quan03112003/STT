"""Transcript cuộc họp: ghi `transcript_segments` (meeting_id) và export JSON blocks→segments."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import BadRequestError, ForbiddenError
from src.core.logging import get_logger
from src.db.models import Meeting, MeetingParticipant, TranscriptSegment, User
from src.db.session import SessionLocal
from src.models.meeting import (
    IngestMeetingTranscriptRequest,
    MeetingTranscriptBlock,
    MeetingTranscriptResponse,
    MeetingTranscriptSegmentOut,
    MeetingTranscriptSpeaker,
)
from src.models.operation import OperationSourceType, OperationStatus, OperationType
from src.services import meeting_service, operation_service
from src.services.curator_diff import (
    build_correction_spans,
    is_curator_authored,
    is_curator_unresolved,
)
from src.services.risk_assessor_router import prewarm_risk_assessor

logger = get_logger(__name__)

# Gom segment theo cửa sổ thời gian cố định khi export (không có bảng blocks).
DEFAULT_BLOCK_MS = 450_000  # 7 phút 30 giây — khớp ví dụ JSON


def _ms_clock(ms: int) -> str:
    total = max(0, ms) // 1000
    h, m, s = total // 3600, (total % 3600) // 60, total % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _speaker_label(meeting: Meeting, user: User) -> str:
    role = "Host" if meeting.host_id == user.id else "Member"
    return f"{role} - {user.full_name}"


def _require_meeting_member(meeting: Meeting, user: User) -> None:
    is_member = meeting.host_id == user.id or any(p.user_id == user.id for p in meeting.participants)
    if not is_member:
        raise ForbiddenError("Bạn không có quyền xem transcript cuộc họp này")


def _participant_user_ids(meeting: Meeting) -> set[uuid.UUID]:
    ids = {p.user_id for p in meeting.participants}
    ids.add(meeting.host_id)
    return ids


def _build_speakers(db: Session, meeting: Meeting) -> list[MeetingTranscriptSpeaker]:
    """Chỉ người từng vào phòng (+ host)."""
    by_id: dict[uuid.UUID, MeetingParticipant] = {p.user_id: p for p in meeting.participants}
    ordered_ids: list[uuid.UUID] = []
    if meeting.host_id not in ordered_ids:
        ordered_ids.append(meeting.host_id)
    for p in meeting.participants:
        if p.user_id not in ordered_ids:
            ordered_ids.append(p.user_id)

    speakers: list[MeetingTranscriptSpeaker] = []
    for uid in ordered_ids:
        user = db.get(User, uid)
        if user is None:
            continue
        # Host luôn có trong speakers dù chưa có dòng participant (edge case)
        if uid != meeting.host_id and uid not in by_id:
            continue
        speakers.append(
            MeetingTranscriptSpeaker(
                speaker_user_id=user.id,
                speaker_label=_speaker_label(meeting, user),
                is_host=meeting.host_id == user.id,
                display_name=(user.full_name or user.email or "").strip(),
                avatar_url=user.avatar_url,
            )
        )
    return speakers


def _load_segments(db: Session, meeting_id: uuid.UUID) -> list[TranscriptSegment]:
    return list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.meeting_id == meeting_id)
            .order_by(TranscriptSegment.start_ms.asc(), TranscriptSegment.id.asc())
        ).all()
    )


def _group_blocks(
    rows: list[TranscriptSegment],
    *,
    block_ms: int = DEFAULT_BLOCK_MS,
    label_by_user: dict[uuid.UUID, str],
) -> list[MeetingTranscriptBlock]:
    if not rows:
        return []

    def finalize(block: MeetingTranscriptBlock) -> MeetingTranscriptBlock:
        """Block cuối phải dừng ở segment cuối, không hiển thị cửa sổ 7:30 giả."""
        actual_end = max((segment.end_ms for segment in block.segments), default=block.start_ms)
        block.end_ms = max(block.start_ms, actual_end)
        block.header = f"{block.block_id} [{_ms_clock(block.start_ms)} - {_ms_clock(block.end_ms)}]"
        return block

    blocks: list[MeetingTranscriptBlock] = []
    current: MeetingTranscriptBlock | None = None
    seg_n = 0

    for row in rows:
        block_idx = row.start_ms // block_ms
        block_start = block_idx * block_ms
        block_end = block_start + block_ms
        if current is None or current.start_ms != block_start:
            if current is not None:
                blocks.append(finalize(current))
            n = len(blocks) + 1
            current = MeetingTranscriptBlock(
                block_id=f"B{n}",
                header=f"Block {n} [{_ms_clock(block_start)} - {_ms_clock(block_end)}]",
                start_ms=block_start,
                end_ms=block_end,
                segments=[],
            )
        seg_n += 1
        speaker_uid = row.speaker_user_id
        label = row.speaker_label
        if speaker_uid is not None and speaker_uid in label_by_user:
            label = label_by_user[speaker_uid]
        assert current is not None
        current.segments.append(
            MeetingTranscriptSegmentOut(
                id=f"S{seg_n}",
                start_ms=row.start_ms,
                end_ms=row.end_ms,
                text_raw=row.text_raw or "",
                text_cleaned=row.text_cleaned or "",
                speaker_label=label,
                speaker_user_id=speaker_uid,
                confidence=row.confidence,
                needs_review=row.needs_review,
                words=row.words,
                text_cleaned_by=row.text_cleaned_by,
                # DÙNG CHUNG hàm căn với màn file MP3 (`voice_service.get_transcript`) —
                # hai màn duyệt phải cho ra cùng một tập span cho cùng một đoạn, nếu không
                # "vàng" lại có hai nghĩa khác nhau tuỳ người dùng đang đứng ở màn nào.
                curator_called=is_curator_authored(
                    row.text_raw, row.text_cleaned, row.text_cleaned_by
                ),
                curator_unresolved=is_curator_unresolved(
                    row.text_raw, row.text_cleaned, row.text_cleaned_by
                ),
                curator_spans=(
                    build_correction_spans(
                        row.text_raw or "",
                        row.text_cleaned,
                        row.words,
                        segment_start_ms=row.start_ms,
                        segment_end_ms=row.end_ms,
                    )
                    if is_curator_authored(
                        row.text_raw, row.text_cleaned, row.text_cleaned_by
                    )
                    else None
                ),
            )
        )

    if current is not None:
        blocks.append(finalize(current))
    return blocks


def get_meeting_transcript(db: Session, user: User, meeting_id: uuid.UUID) -> MeetingTranscriptResponse:
    meeting = meeting_service._load_meeting(db, meeting_id)
    _require_meeting_member(meeting, user)

    speakers = _build_speakers(db, meeting)
    label_by_user = {s.speaker_user_id: s.speaker_label for s in speakers}
    rows = _load_segments(db, meeting_id)
    blocks = _group_blocks(rows, label_by_user=label_by_user)

    active_operation = operation_service.get_current_operation(
        OperationSourceType.MEETING,
        meeting_id,
        OperationType.RETRANSCRIBE,
    )
    operation_processing = active_operation is not None and active_operation.status in {
        OperationStatus.QUEUED,
        OperationStatus.RUNNING,
        OperationStatus.CANCEL_REQUESTED,
    }

    if operation_processing:
        status = "processing"
    elif meeting.progress_pct == 100:
        # Modal đã trả kết quả, kể cả trường hợp recording im lặng nên không sinh segment.
        # Đây vẫn là terminal state; client không được poll vô hạn ở 100%.
        status = "done"
    elif not rows and meeting.rq_job_id and meeting.progress_pct is not None and meeting.progress_pct < 100:
        status = "processing"
    elif not rows:
        status = "empty"
    else:
        status = "done"

    duration = meeting_service._duration_sec(meeting)
    if duration <= 0 and rows:
        duration = max(1, (rows[-1].end_ms + 999) // 1000)

    return MeetingTranscriptResponse(
        meeting_id=meeting.id,
        title=meeting.title,
        total_duration_sec=duration,
        status=status,
        progress_stage=meeting.progress_stage,
        progress_pct=meeting.progress_pct,
        speakers=speakers,
        blocks=blocks,
        active_operation=active_operation,
        # Ngưỡng tô đỏ do backend quyết định, FE không tự đoán — giống `voice` trả
        # `confidence_threshold`, để hai màn duyệt không lệch ngưỡng.
        confidence_threshold=get_settings().stt_confidence_threshold,
        # Nguồn audio cho bấm-nghe. None khi cuộc họp chưa có bản ghi -> FE tắt nút nghe
        # thay vì trỏ vào một URL 404.
        recording_url=(
            f"/api/v1/meetings/{meeting.id}/recording" if meeting.recording_object_key else None
        ),
    )


def _transcribe_speaker_audio(audio_path: Path) -> list[dict[str, object]]:
    from src.services.transcription import transcribe_audio_with_segments

    _result, timed = transcribe_audio_with_segments(str(audio_path))
    return [
        {"start_ms": seg.start_ms, "end_ms": seg.end_ms, "text_raw": seg.text.strip()}
        for seg in timed
        if seg.text.strip()
    ]


def replace_meeting_transcript(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    payload: IngestMeetingTranscriptRequest,
) -> MeetingTranscriptResponse:
    """Xoá segment cũ của meeting rồi ghi lại từ STT (job_id=NULL, meeting_id set)."""
    meeting = meeting_service._load_meeting(db, meeting_id)
    _require_meeting_member(meeting, user)

    allowed = _participant_user_ids(meeting)
    label_by_user: dict[uuid.UUID, str] = {}
    for uid in allowed:
        u = db.get(User, uid)
        if u is not None:
            label_by_user[uid] = _speaker_label(meeting, u)

    for i, seg in enumerate(payload.segments):
        if seg.end_ms < seg.start_ms:
            raise BadRequestError(f"segments[{i}]: end_ms phải >= start_ms")

    db.execute(delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id))

    for seg in sorted(payload.segments, key=lambda s: (s.start_ms, s.end_ms)):
        speaker_uid = seg.speaker_user_id
        label = seg.speaker_label
        if speaker_uid is not None and speaker_uid not in allowed:
            # Chỉ gắn user trong phòng; ngoài tập → bỏ id, giữ label tạm nếu có
            speaker_uid = None
        if speaker_uid is not None:
            label = label_by_user.get(speaker_uid) or label

        db.add(
            TranscriptSegment(
                job_id=None,
                meeting_id=meeting.id,
                chunk_index=seg.chunk_index,
                start_ms=seg.start_ms,
                end_ms=seg.end_ms,
                text_raw=seg.text_raw.strip(),
                text_cleaned=(seg.text_cleaned or "").strip() or None,
                speaker_label=label,
                speaker_user_id=speaker_uid,
            )
        )

    db.commit()
    return get_meeting_transcript(db, user, meeting_id)


def ingest_speaker_audio_from_path(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    audio_path: Path,
    *,
    offset_ms: int = 0,
) -> list[dict[str, object]]:
    """STT từ file đã lưu (ưu tiên MP3) → ghi `transcript_segments` + trả segment có start/end_ms."""
    meeting = meeting_service._load_meeting(db, meeting_id)
    _require_meeting_member(meeting, user)

    allowed = _participant_user_ids(meeting)
    if user.id not in allowed:
        raise ForbiddenError("Bạn không thuộc cuộc họp này")
    if offset_ms < 0:
        raise BadRequestError("offset_ms phải >= 0")
    if not audio_path.is_file():
        raise BadRequestError("File audio không tồn tại")

    try:
        timed = _transcribe_speaker_audio(audio_path)
    except Exception as exc:
        logger.exception("STT speaker audio failed meeting=%s user=%s", meeting_id, user.id)
        raise BadRequestError(f"Không nhận dạng được giọng nói: {exc}") from exc

    label = _speaker_label(meeting, user)
    db.execute(
        delete(TranscriptSegment).where(
            TranscriptSegment.meeting_id == meeting_id,
            TranscriptSegment.speaker_user_id == user.id,
        )
    )

    saved: list[dict[str, object]] = []
    for seg in timed:
        text = str(seg["text_raw"])
        start_raw = int(seg["start_ms"])
        end_raw = int(seg["end_ms"])
        start_ms = offset_ms + start_raw
        end_ms = offset_ms + max(end_raw, start_raw)
        db.add(
            TranscriptSegment(
                job_id=None,
                meeting_id=meeting.id,
                chunk_index=None,
                start_ms=start_ms,
                end_ms=end_ms,
                text_raw=text,
                text_cleaned=None,
                speaker_label=label,
                speaker_user_id=user.id,
            )
        )
        saved.append({"start_ms": start_ms, "end_ms": end_ms, "text_raw": text})

    db.commit()
    logger.info(
        "Ingested %s speaker segments meeting=%s user=%s",
        len(saved),
        meeting_id,
        user.id,
    )
    return saved


def ingest_speaker_audio(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    audio_bytes: bytes,
    *,
    filename: str | None = None,
    offset_ms: int = 0,
) -> MeetingTranscriptResponse:
    """STT audio mic của 1 user → ghi `transcript_segments` với `speaker_user_id` chắc chắn.

    Mỗi người 1 track (upload từ FE) → không cần diarization. Ghi đè segment cũ của đúng user đó.
    `offset_ms`: mốc bắt đầu file so với `meetings.started_at` (ms).
    """
    if not audio_bytes:
        raise BadRequestError("File audio trống")

    suffix = Path(filename or "speaker.mp3").suffix or ".mp3"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = Path(tmp.name)
        ingest_speaker_audio_from_path(db, user, meeting_id, tmp_path, offset_ms=offset_ms)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
    return get_meeting_transcript(db, user, meeting_id)


def _offset_da_biet(db: Session, meeting_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """Mốc bắt đầu file mic của 1 người so với `meetings.started_at`.

    Ba nguồn, giảm dần độ tin cậy:
    1. File meta `{user_id}.json` do `create_recording_anchor` ghi (đồng hồ SERVER — chuẩn nhất).
    2. `start_ms` nhỏ nhất trong segment cũ của chính người đó — dùng khi đĩa local đã mất
       (Render xoá `data/` mỗi lần redeploy) nhưng DB còn transcript của lần chạy trước.
    3. `0` — chấp nhận lệch. Một người nói thì không ảnh hưởng; nhiều người thì thứ tự
       xen kẽ có thể sai, nên có cảnh báo ở log.
    """
    from src.services import meeting_speaker_service

    anchor = meeting_speaker_service._load_recording_anchor(meeting_id, user_id)
    if anchor is not None:
        return anchor

    cu = db.scalar(
        select(func.min(TranscriptSegment.start_ms)).where(
            TranscriptSegment.meeting_id == meeting_id,
            TranscriptSegment.speaker_user_id == user_id,
        )
    )
    if cu is not None:
        return int(cu)

    logger.warning(
        "Không có anchor lẫn segment cũ cho meeting=%s user=%s — dùng offset 0, "
        "thứ tự xen kẽ giữa nhiều người nói có thể lệch",
        meeting_id,
        user_id,
    )
    return 0


def _tai_mp3_nguoi_noi(meeting_id: uuid.UUID, user_id: uuid.UUID) -> tuple[Path | None, bool]:
    """Đường dẫn MP3 mic của 1 người. Trả `(path, la_file_tam)`.

    Ưu tiên đĩa local; mất rồi thì kéo từ R2 (`r2_key_speaker`). Đây là lý do nhận dạng lại
    vẫn giữ được `speaker_user_id`: mỗi người vẫn có track riêng, không phải tách giọng từ
    file mix.
    """
    from src.services import meeting_speaker_service

    local = meeting_speaker_service.speaker_mp3_path(meeting_id, user_id)
    if local.is_file():
        return local, False

    from src.security.recording_store import download_to_local, r2_key_speaker

    dest = Path(tempfile.gettempdir()) / f"restt-{meeting_id}-{user_id}.mp3"
    if download_to_local(r2_key_speaker(meeting_id, user_id), dest):
        return dest, True
    return None, False


def retranscribe_meeting(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
) -> MeetingTranscriptResponse:
    """Chạy lại STT cho TỪNG người nói, giữ nguyên `speaker_user_id`.

    KHÔNG tách giọng từ file mix: mỗi người có track mic riêng nên danh tính là FK cứng tới
    `users`, không phải phỏng đoán `SPEAKER_00`. Đây là điểm mạnh của nhánh họp so với nhánh
    upload MP3 — chạy lại từ mix sẽ ĐÁNH ĐỔI danh tính chắc chắn lấy danh tính suy đoán.

    Chỉ HOST được gọi: nó ghi đè transcript của mọi người, không phải chỉ của người bấm.
    """
    meeting = meeting_service._load_meeting(db, meeting_id)
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng được nhận dạng lại cuộc họp")

    nguoi_can_chay = sorted(_participant_user_ids(meeting), key=str)
    da_chay: list[uuid.UUID] = []
    khong_co_audio: list[uuid.UUID] = []
    staged: list[tuple[uuid.UUID, str, int, int, str]] = []

    for uid in nguoi_can_chay:
        nguoi = db.get(User, uid)
        if nguoi is None:
            continue
        duong_dan, la_tam = _tai_mp3_nguoi_noi(meeting_id, uid)
        if duong_dan is None:
            khong_co_audio.append(uid)
            continue
        try:
            if run_id is not None:
                operation_service.check_active(run_id)
            offset = _offset_da_biet(db, meeting_id, uid)
            label = _speaker_label(meeting, nguoi)
            for seg in _transcribe_speaker_audio(duong_dan):
                start_raw = int(seg["start_ms"])
                end_raw = int(seg["end_ms"])
                staged.append(
                    (
                        uid,
                        label,
                        offset + start_raw,
                        offset + max(end_raw, start_raw),
                        str(seg["text_raw"]),
                    )
                )
            da_chay.append(uid)
        finally:
            if la_tam:
                try:
                    duong_dan.unlink(missing_ok=True)
                except Exception:
                    pass

    if not da_chay:
        raise BadRequestError(
            "Không tìm thấy file ghi âm của người nói nào để nhận dạng lại. "
            "Bản ghi có thể đã bị xoá theo hạn lưu trữ."
        )

    if run_id is not None:
        operation_service.check_active(run_id)

    def _swap() -> None:
        # Chỉ thay các track đã nhận dạng thành công. Nếu một người đã mất file audio,
        # transcript ổn định trước đó của họ vẫn phải được giữ nguyên.
        db.execute(
            delete(TranscriptSegment).where(
                TranscriptSegment.meeting_id == meeting_id,
                TranscriptSegment.speaker_user_id.in_(da_chay),
            )
        )
        for uid, label, start_ms, end_ms, text in sorted(staged, key=lambda item: (item[2], item[3])):
            db.add(
                TranscriptSegment(
                    job_id=None,
                    meeting_id=meeting_id,
                    chunk_index=None,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text_raw=text,
                    text_cleaned=None,
                    speaker_label=label,
                    speaker_user_id=uid,
                )
            )
        meeting.progress_stage = "transcript_ready"
        meeting.progress_pct = 100
        meeting.rq_job_id = None
        db.commit()

    if run_id is not None:
        with operation_service.completion_guard(run_id):
            _swap()
            operation_service.mark_succeeded(run_id)
    else:
        _swap()

    logger.info(
        "Nhận dạng lại meeting=%s: %s người xong, %s người không có audio",
        meeting_id,
        len(da_chay),
        len(khong_co_audio),
    )
    return get_meeting_transcript(db, user, meeting_id)


def run_retranscribe_meeting_job(
    user_id: uuid.UUID,
    meeting_id: uuid.UUID,
    run_id: uuid.UUID,
) -> None:
    db = SessionLocal()
    try:
        operation_service.mark_running(run_id)
        # Cùng lý do như nhánh file MP3 (`audio_pipeline_service._transcribe`): tới dòng này
        # là lượt nhận dạng lại đã THỰC SỰ chạy, nên chắc chắn sẽ cần Risk Assessor. Hâm nền,
        # một lần cho mỗi run_id, không bao giờ ném lỗi ra ngoài.
        prewarm_risk_assessor(str(run_id))
        user = db.get(User, user_id)
        if user is None:
            raise BadRequestError("Không tìm thấy người dùng")
        with operation_service.operation_context(run_id):
            retranscribe_meeting(db, user, meeting_id, run_id)
    except operation_service.OperationCanceled:
        db.rollback()
        logger.info(
            "STALE_RESULT_DISCARDED operation_run_id=%s operation_type=retranscribe source_id=%s",
            run_id,
            meeting_id,
        )
    except Exception:
        db.rollback()
        operation_service.mark_failed(run_id)
        meeting = db.get(Meeting, meeting_id)
        if meeting is not None:
            meeting.progress_stage = "failed_transcription"
            meeting.progress_pct = None
            db.commit()
        logger.exception("Meeting retranscription failed meeting=%s run=%s", meeting_id, run_id)
        raise
    finally:
        db.close()
