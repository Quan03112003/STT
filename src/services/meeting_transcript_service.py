"""Transcript cuộc họp: ghi `transcript_segments` (meeting_id) và export JSON blocks→segments."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.core.exceptions import BadRequestError, ForbiddenError
from src.core.logging import get_logger
from src.db.models import Meeting, MeetingParticipant, TranscriptSegment, User
from src.models.meeting import (
    IngestMeetingTranscriptRequest,
    MeetingTranscriptBlock,
    MeetingTranscriptResponse,
    MeetingTranscriptSegmentOut,
    MeetingTranscriptSpeaker,
)
from src.services import meeting_service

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

    blocks: list[MeetingTranscriptBlock] = []
    current: MeetingTranscriptBlock | None = None
    seg_n = 0

    for row in rows:
        block_idx = row.start_ms // block_ms
        block_start = block_idx * block_ms
        block_end = block_start + block_ms
        if current is None or current.start_ms != block_start:
            if current is not None:
                blocks.append(current)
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
            )
        )

    if current is not None:
        blocks.append(current)
    return blocks


def get_meeting_transcript(db: Session, user: User, meeting_id: uuid.UUID) -> MeetingTranscriptResponse:
    meeting = meeting_service._load_meeting(db, meeting_id)
    _require_meeting_member(meeting, user)

    speakers = _build_speakers(db, meeting)
    label_by_user = {s.speaker_user_id: s.speaker_label for s in speakers}
    rows = _load_segments(db, meeting_id)
    blocks = _group_blocks(rows, label_by_user=label_by_user)

    if not rows:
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
        speakers=speakers,
        blocks=blocks,
    )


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

    from src.services.transcription import transcribe_audio_with_segments

    try:
        _result, timed = transcribe_audio_with_segments(str(audio_path))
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
        text = seg.text.strip()
        if not text:
            continue
        start_ms = offset_ms + seg.start_ms
        end_ms = offset_ms + max(seg.end_ms, seg.start_ms)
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
