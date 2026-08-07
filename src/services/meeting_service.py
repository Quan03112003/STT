"""Business logic domain meeting — tạo/join phòng, thành viên thật, chat, ghi âm."""

from __future__ import annotations

import secrets
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from src.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from src.core.logging import get_logger
from src.core.security import hash_password, verify_password
from src.db.enums import MeetingStatus
from src.db.models import Meeting, MeetingMessage, MeetingParticipant, User
from src.models.meeting import (
    MeetingMessageResponse,
    MeetingParticipantResponse,
    MeetingResponse,
    MeetingSummaryResponse,
)

logger = get_logger(__name__)
RECORDINGS_DIR = Path("data/meeting_recordings")


def _ffmpeg_exe() -> str | None:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _save_recording_as_mp3(meeting_id: uuid.UUID, recording_bytes: bytes) -> str:
    """Lưu bản ghi âm hội thoại dạng MP3 (chỉ audio)."""
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    mp3_path = RECORDINGS_DIR / f"{meeting_id}.mp3"
    ffmpeg = _ffmpeg_exe()

    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
        tmp.write(recording_bytes)
        tmp_path = Path(tmp.name)

    try:
        if ffmpeg:
            result = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(tmp_path),
                    "-vn",
                    "-acodec",
                    "libmp3lame",
                    "-q:a",
                    "4",
                    str(mp3_path),
                ],
                capture_output=True,
                check=False,
            )
            if result.returncode == 0 and mp3_path.is_file():
                return str(mp3_path).replace("\\", "/")
            logger.warning("ffmpeg convert mp3 failed: %s", result.stderr[-400:] if result.stderr else "unknown")

        # Fallback: giữ audio-only webm nếu không convert được
        fallback = RECORDINGS_DIR / f"{meeting_id}.webm"
        fallback.write_bytes(recording_bytes)
        return str(fallback).replace("\\", "/")
    finally:
        tmp_path.unlink(missing_ok=True)


def _now() -> datetime:
    return datetime.now(UTC)


def _room_code() -> str:
    token = secrets.token_hex(4).upper()
    return f"PHONG-{token[:4]}-{token[4:]}"


def _duration_sec(meeting: Meeting) -> int:
    if meeting.started_at is None:
        return 0
    end = meeting.ended_at or _now()
    start = meeting.started_at
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    return max(0, int((end - start).total_seconds()))


def _recording_url(meeting: Meeting) -> str | None:
    if not meeting.recording_object_key:
        return None
    return f"/api/v1/meetings/{meeting.id}/recording"


def _load_meeting(db: Session, meeting_id: uuid.UUID) -> Meeting:
    meeting = db.scalar(
        select(Meeting)
        .where(Meeting.id == meeting_id)
        .options(
            selectinload(Meeting.participants),
            selectinload(Meeting.messages),
        )
    )
    if meeting is None:
        raise NotFoundError("Không tìm thấy cuộc họp")
    return meeting


def _require_active_participant(meeting: Meeting, user_id: uuid.UUID) -> MeetingParticipant:
    participant = next((p for p in meeting.participants if p.user_id == user_id and p.left_at is None), None)
    if participant is None:
        raise ForbiddenError("Bạn chưa tham gia phòng họp này")
    return participant


def _to_participant_response(db: Session, meeting: Meeting, participant: MeetingParticipant) -> MeetingParticipantResponse:
    user = db.get(User, participant.user_id)
    if user is None:
        raise NotFoundError("Không tìm thấy người dùng tham gia")
    return MeetingParticipantResponse(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        avatar_url=user.avatar_url,
        is_host=meeting.host_id == user.id,
        is_muted=participant.is_muted,
        is_camera_off=participant.is_camera_off,
        joined_at=participant.joined_at,
        left_at=participant.left_at,
    )


def _to_message_response(db: Session, message: MeetingMessage) -> MeetingMessageResponse:
    sender = db.get(User, message.sender_id)
    return MeetingMessageResponse(
        id=message.id,
        meeting_id=message.meeting_id,
        sender_id=message.sender_id,
        sender_name=sender.full_name if sender else "Người dùng",
        content=message.content,
        created_at=message.created_at,
    )


def _to_meeting_response(db: Session, meeting: Meeting, *, include_messages: bool = True) -> MeetingResponse:
    active = [p for p in meeting.participants if p.left_at is None]
    # khi đã ended vẫn trả toàn bộ người từng tham gia
    shown = active if meeting.status == MeetingStatus.LIVE else meeting.participants
    messages = [_to_message_response(db, m) for m in meeting.messages] if include_messages else []
    return MeetingResponse(
        id=meeting.id,
        title=meeting.title,
        room_name=meeting.room_name,
        status=meeting.status.value,
        host_id=meeting.host_id,
        has_password=bool(meeting.password_hash),
        started_at=meeting.started_at,
        ended_at=meeting.ended_at,
        duration_sec=_duration_sec(meeting),
        recording_url=_recording_url(meeting),
        participants=[_to_participant_response(db, meeting, p) for p in shown],
        messages=messages,
    )


def create_meeting(db: Session, host: User, title: str | None, password: str | None) -> MeetingResponse:
    # Mã đủ entropy → bỏ vòng query check trùng (tiết kiệm 1 round-trip Neon)
    code = _room_code()
    started = _now()
    pwd = (password or "").strip()

    meeting = Meeting(
        host_id=host.id,
        title=(title or f"Họp của {host.full_name}").strip()[:255],
        room_name=code,
        status=MeetingStatus.LIVE,
        # bcrypt chậm cố ý (~200ms+) — chỉ hash khi có mật khẩu
        password_hash=hash_password(pwd) if pwd else None,
        started_at=started,
    )
    db.add(meeting)
    db.flush()

    participant = MeetingParticipant(
        meeting_id=meeting.id,
        user_id=host.id,
        joined_at=started,
        is_muted=False,
        is_camera_off=False,
    )
    db.add(participant)
    db.commit()

    # Trả response ngay từ object đã có — không SELECT lại toàn bộ phòng
    return MeetingResponse(
        id=meeting.id,
        title=meeting.title,
        room_name=meeting.room_name,
        status=meeting.status.value,
        host_id=meeting.host_id,
        has_password=bool(meeting.password_hash),
        started_at=meeting.started_at,
        ended_at=None,
        duration_sec=0,
        recording_url=None,
        participants=[
            MeetingParticipantResponse(
                user_id=host.id,
                email=host.email,
                full_name=host.full_name,
                avatar_url=host.avatar_url,
                is_host=True,
                is_muted=False,
                is_camera_off=False,
                joined_at=started,
                left_at=None,
            )
        ],
        messages=[],
    )


def join_meeting(db: Session, user: User, room_name: str, password: str | None) -> MeetingResponse:
    meeting = db.scalar(
        select(Meeting)
        .where(Meeting.room_name == room_name.strip().upper())
        .options(selectinload(Meeting.participants), selectinload(Meeting.messages))
    )
    if meeting is None:
        # thử không upper nếu user gõ đúng
        meeting = db.scalar(
            select(Meeting)
            .where(Meeting.room_name == room_name.strip())
            .options(selectinload(Meeting.participants), selectinload(Meeting.messages))
        )
    if meeting is None:
        raise NotFoundError("Phòng không tồn tại")
    if meeting.status == MeetingStatus.ENDED:
        raise BadRequestError("Cuộc họp đã kết thúc")
    if meeting.password_hash and not verify_password(password or "", meeting.password_hash):
        raise ForbiddenError("Sai mật khẩu phòng họp")

    existing = next((p for p in meeting.participants if p.user_id == user.id), None)
    if existing is None:
        db.add(
            MeetingParticipant(
                meeting_id=meeting.id,
                user_id=user.id,
                joined_at=_now(),
                is_muted=False,
                is_camera_off=False,
            )
        )
    else:
        existing.left_at = None
        existing.joined_at = _now()

    if meeting.status == MeetingStatus.SCHEDULED:
        meeting.status = MeetingStatus.LIVE
        meeting.started_at = meeting.started_at or _now()

    db.commit()
    return _to_meeting_response(db, _load_meeting(db, meeting.id))


def get_meeting(db: Session, user: User, meeting_id: uuid.UUID) -> MeetingResponse:
    meeting = _load_meeting(db, meeting_id)
    participant = next((p for p in meeting.participants if p.user_id == user.id), None)
    is_host = meeting.host_id == user.id

    if participant is None and not is_host:
        raise ForbiddenError("Bạn không có quyền xem cuộc họp này")

    # Đã rời phòng live → không xem/poll lại được (tránh kẹt lại UI phòng họp)
    if (
        meeting.status == MeetingStatus.LIVE
        and participant is not None
        and participant.left_at is not None
        and not is_host
    ):
        raise ForbiddenError("Bạn đã rời phòng họp này")

    return _to_meeting_response(db, meeting)


def list_my_meetings(
    db: Session,
    user: User,
    *,
    q: str | None = None,
    recordings_only: bool = False,
) -> list[MeetingSummaryResponse]:
    stmt = (
        select(Meeting)
        .outerjoin(MeetingParticipant, MeetingParticipant.meeting_id == Meeting.id)
        .where(or_(Meeting.host_id == user.id, MeetingParticipant.user_id == user.id))
        .options(selectinload(Meeting.participants))
        .distinct()
        .order_by(Meeting.created_at.desc())
    )
    meetings = list(db.scalars(stmt).unique().all())
    needle = (q or "").strip().lower()
    results: list[MeetingSummaryResponse] = []
    for m in meetings:
        # Ẩn phòng đang live mà user đã leave (trừ chủ phòng)
        if m.status == MeetingStatus.LIVE and m.host_id != user.id:
            mine = next((p for p in m.participants if p.user_id == user.id), None)
            if mine is not None and mine.left_at is not None:
                continue

        if recordings_only and not m.recording_object_key:
            continue

        if needle:
            hay = f"{m.title} {m.room_name} {m.status.value}".lower()
            if needle not in hay:
                continue

        results.append(
            MeetingSummaryResponse(
                id=m.id,
                title=m.title,
                room_name=m.room_name,
                status=m.status.value,
                started_at=m.started_at,
                ended_at=m.ended_at,
                duration_sec=_duration_sec(m),
                recording_url=_recording_url(m),
                participant_count=len(m.participants),
            )
        )
    return results


def delete_recording(db: Session, user: User, meeting_id: uuid.UUID) -> MeetingSummaryResponse:
    """Xóa file ghi âm trên đĩa + clear `recording_object_key`. Chủ phòng hoặc người từng tham gia."""
    meeting = _load_meeting(db, meeting_id)
    is_member = any(p.user_id == user.id for p in meeting.participants) or meeting.host_id == user.id
    if not is_member:
        raise ForbiddenError("Bạn không có quyền xóa ghi âm này")
    if not meeting.recording_object_key:
        raise NotFoundError("Cuộc họp chưa có file ghi âm")

    path = Path(meeting.recording_object_key)
    if path.is_file():
        path.unlink()

    meeting.recording_object_key = None
    db.commit()
    db.refresh(meeting)

    return MeetingSummaryResponse(
        id=meeting.id,
        title=meeting.title,
        room_name=meeting.room_name,
        status=meeting.status.value,
        started_at=meeting.started_at,
        ended_at=meeting.ended_at,
        duration_sec=_duration_sec(meeting),
        recording_url=None,
        participant_count=len(meeting.participants),
    )


def send_message(db: Session, user: User, meeting_id: uuid.UUID, content: str) -> MeetingMessageResponse:
    meeting = _load_meeting(db, meeting_id)
    if meeting.status != MeetingStatus.LIVE:
        raise BadRequestError("Phòng đã kết thúc, không gửi được tin nhắn")
    _require_active_participant(meeting, user.id)

    message = MeetingMessage(meeting_id=meeting.id, sender_id=user.id, content=content.strip())
    db.add(message)
    db.commit()
    db.refresh(message)
    return _to_message_response(db, message)


def update_media(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    is_muted: bool | None,
    is_camera_off: bool | None,
) -> MeetingResponse:
    meeting = _load_meeting(db, meeting_id)
    participant = _require_active_participant(meeting, user.id)
    if is_muted is not None:
        participant.is_muted = is_muted
    if is_camera_off is not None:
        participant.is_camera_off = is_camera_off
    db.commit()
    return _to_meeting_response(db, _load_meeting(db, meeting.id))


def leave_meeting(db: Session, user: User, meeting_id: uuid.UUID) -> MeetingResponse:
    meeting = _load_meeting(db, meeting_id)
    participant = next((p for p in meeting.participants if p.user_id == user.id and p.left_at is None), None)
    if participant is not None:
        participant.left_at = _now()
        db.commit()
    return _to_meeting_response(db, _load_meeting(db, meeting.id))


def end_meeting(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    recording_bytes: bytes | None,
    recording_filename: str | None = None,
) -> MeetingResponse:
    """Chỉ chủ phòng được kết thúc + lưu ghi âm MP3. Thành viên dùng leave_meeting."""
    del recording_filename  # client có thể gửi webm tạm; server luôn convert sang mp3
    meeting = _load_meeting(db, meeting_id)
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng mới được kết thúc cuộc họp")

    if meeting.status == MeetingStatus.ENDED:
        return _to_meeting_response(db, meeting)

    meeting.status = MeetingStatus.ENDED
    meeting.ended_at = _now()
    for participant in meeting.participants:
        if participant.left_at is None:
            participant.left_at = meeting.ended_at

    if recording_bytes:
        meeting.recording_object_key = _save_recording_as_mp3(meeting.id, recording_bytes)

    db.commit()
    return _to_meeting_response(db, _load_meeting(db, meeting.id))


def get_recording_path(db: Session, user: User, meeting_id: uuid.UUID) -> Path:
    meeting = _load_meeting(db, meeting_id)
    is_member = any(p.user_id == user.id for p in meeting.participants) or meeting.host_id == user.id
    if not is_member:
        raise ForbiddenError("Bạn không có quyền tải ghi âm")
    if not meeting.recording_object_key:
        raise NotFoundError("Cuộc họp chưa có bản ghi âm")
    path = Path(meeting.recording_object_key)
    if not path.is_file():
        raise NotFoundError("File ghi âm không còn trên máy chủ")
    return path


def recording_media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        return "audio/mpeg"
    if suffix == ".webm":
        return "audio/webm"
    return "application/octet-stream"
