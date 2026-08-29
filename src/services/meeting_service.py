"""Business logic domain meeting — tạo/join phòng, thành viên thật, chat, ghi âm."""

from __future__ import annotations

import secrets
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Uuid, column, delete, exists, func, insert, or_, select, table
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from src.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from src.core.logging import get_logger
from src.core.security import hash_password, verify_password
from src.db.enums import MeetingStatus
from src.db.models import (
    Meeting,
    MeetingMessage,
    MeetingParticipant,
    Person,
    SummaryItem,
    TranscriptSegment,
    User,
)
from src.models.meeting import (
    MeetingInviteResponse,
    MeetingMessageResponse,
    MeetingParticipantResponse,
    MeetingResponse,
    MeetingSummaryResponse,
)

logger = get_logger(__name__)
RECORDINGS_DIR = Path("data/meeting_recordings")
_meeting_invites = table(
    "meeting_invites",
    column("id", Uuid()),
    column("meeting_id", Uuid()),
    column("email"),
    column("invited_by", Uuid()),
    column("person_id", Uuid()),
    column("created_at"),
)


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


def _processing_status(meeting: Meeting, *, has_transcript: bool, has_summary: bool) -> str:
    """Derive a stable client lifecycle without adding another DB column."""
    if meeting.status == MeetingStatus.LIVE:
        return "live"
    stage = meeting.progress_stage or ""
    if stage.startswith("failed_"):
        return "failed"
    if has_summary:
        return "ready"
    if stage == "summarizing":
        return "processing"
    if stage == "transcript_ready" or has_transcript:
        return "transcript_ready"
    return "processing"


def _person_id_for_user(db: Session, user_id: uuid.UUID) -> uuid.UUID:
    """Lấy hoặc tạo `persons.id` tương ứng với tài khoản đăng nhập."""
    person = db.scalar(select(Person).where(Person.user_id == user_id).limit(1))
    if person is not None:
        return person.id

    user = db.get(User, user_id)
    if user is None:
        raise BadRequestError("Tài khoản không tồn tại")

    # Tài khoản được tạo sau migration `persons` chưa có backfill tự động. Tạo hồ sơ ngay
    # trong transaction meeting để cả tài khoản mới lẫn dữ liệu cũ tự phục hồi an toàn.
    person = Person(full_name=user.full_name, user_id=user.id)
    db.add(person)
    db.flush()
    return person.id


def create_meeting_invitation(
    db: Session,
    host: User,
    meeting_id: uuid.UUID,
    recipient_email: str,
) -> None:
    """Tạo thư mời trong ứng dụng cho user đã đăng ký; chỉ host được gửi."""
    meeting = _load_meeting(db, meeting_id)
    if meeting.host_id != host.id:
        raise ForbiddenError("Chỉ chủ phòng mới có thể mời người tham gia")
    if meeting.status == MeetingStatus.ENDED:
        raise BadRequestError("Cuộc họp đã kết thúc")

    email = recipient_email.strip().lower()
    recipient = db.scalar(select(User).where(func.lower(User.email) == email, User.is_active.is_(True)))
    if recipient is None:
        raise NotFoundError("Không tìm thấy tài khoản đang hoạt động với email này")
    if recipient.id == host.id:
        raise BadRequestError("Bạn đã ở trong cuộc họp này")

    # Gửi lại cùng một lời mời là thành công idempotent: người nhận vẫn chỉ thấy một mục,
    # còn chủ phòng nhận toast ✓ thay vì một lỗi giả "đã nhận lời mời".
    existing_invite = db.scalar(
        select(_meeting_invites.c.id)
        .where(
            _meeting_invites.c.meeting_id == meeting.id,
            func.lower(_meeting_invites.c.email) == recipient.email.lower(),
        )
        .limit(1)
    )
    if existing_invite is not None:
        return

    try:
        db.execute(
            insert(_meeting_invites).values(
                id=uuid.uuid4(),
                meeting_id=meeting.id,
                email=recipient.email.lower(),
                invited_by=host.id,
                person_id=_person_id_for_user(db, recipient.id),
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        error_text = str(exc)
        if (
            "uq_meeting_invites_meeting_email" in error_text
            or "meeting_invites.meeting_id, meeting_invites.email" in error_text
        ):
            return
        raise


def list_my_meeting_invitations(db: Session, user: User) -> list[MeetingInviteResponse]:
    """Danh sách lời mời còn hiệu lực để hiển thị tại chuông thông báo."""
    rows = db.execute(
        select(
            _meeting_invites.c.id,
            _meeting_invites.c.meeting_id,
            _meeting_invites.c.invited_by,
            _meeting_invites.c.created_at,
        )
        .where(func.lower(_meeting_invites.c.email) == user.email.lower())
        .order_by(_meeting_invites.c.created_at.desc())
    ).all()
    invitations: list[MeetingInviteResponse] = []
    for invite_id, meeting_id, invited_by, created_at in rows:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None or meeting.status == MeetingStatus.ENDED:
            continue
        inviter = db.get(User, invited_by) if invited_by is not None else None
        invitations.append(
            MeetingInviteResponse(
                id=invite_id,
                meeting_id=meeting.id,
                meeting_title=meeting.title,
                room_name=meeting.room_name,
                invited_by_name=inviter.full_name if inviter is not None else "Một thành viên",
                created_at=created_at,
            )
        )
    return invitations


def accept_meeting_invitation(db: Session, user: User, invite_id: uuid.UUID) -> MeetingResponse:
    """Chấp nhận mời, ghi participant và xoá notification để không hiện lại."""
    invite = db.execute(
        select(_meeting_invites.c.meeting_id)
        .where(_meeting_invites.c.id == invite_id, func.lower(_meeting_invites.c.email) == user.email.lower())
    ).first()
    if invite is None:
        raise NotFoundError("Lời mời không tồn tại hoặc không thuộc về bạn")

    meeting = _load_meeting(db, invite.meeting_id)
    if meeting.status == MeetingStatus.ENDED:
        raise BadRequestError("Cuộc họp đã kết thúc")
    participant = next((p for p in meeting.participants if p.user_id == user.id), None)
    if participant is None:
        db.add(
            MeetingParticipant(
                meeting_id=meeting.id,
                person_id=_person_id_for_user(db, user.id),
                user_id=user.id,
                joined_at=_now(),
                is_muted=False,
                is_camera_off=False,
            )
        )
    else:
        participant.left_at = None
        participant.joined_at = _now()

    db.execute(delete(_meeting_invites).where(_meeting_invites.c.id == invite_id))
    db.commit()
    return _to_meeting_response(db, _load_meeting(db, meeting.id))


def decline_meeting_invitation(db: Session, user: User, invite_id: uuid.UUID) -> None:
    """Từ chối lời mời thuộc tài khoản hiện tại và gỡ nó khỏi chuông thông báo."""
    result = db.execute(
        delete(_meeting_invites).where(
            _meeting_invites.c.id == invite_id,
            func.lower(_meeting_invites.c.email) == user.email.lower(),
        )
    )
    if result.rowcount == 0:
        raise NotFoundError("Lời mời không tồn tại hoặc không thuộc về bạn")
    db.commit()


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
        mode=meeting.mode,
        status=meeting.status.value,
        host_id=meeting.host_id,
        has_password=bool(meeting.password_hash),
        started_at=meeting.started_at,
        ended_at=meeting.ended_at,
        duration_sec=_duration_sec(meeting),
        recording_url=_recording_url(meeting),
        progress_stage=meeting.progress_stage,
        progress_pct=meeting.progress_pct,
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
        person_id=_person_id_for_user(db, host.id),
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
        mode=meeting.mode,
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
    existing = next((p for p in meeting.participants if p.user_id == user.id), None)
    # Người đã là participant (kể cả vừa chấp nhận lời mời in-app) không phải nhập lại password.
    if meeting.password_hash and existing is None and not verify_password(password or "", meeting.password_hash):
        raise ForbiddenError("Sai mật khẩu phòng họp")

    if existing is None:
        db.add(
            MeetingParticipant(
                meeting_id=meeting.id,
                person_id=_person_id_for_user(db, user.id),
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
    meeting_ids = [meeting.id for meeting in meetings]
    transcript_meeting_ids = set(
        db.scalars(
            select(TranscriptSegment.meeting_id)
            .where(TranscriptSegment.meeting_id.in_(meeting_ids))
            .distinct()
        ).all()
    )
    summary_meeting_ids = set(
        db.scalars(
            select(SummaryItem.meeting_id)
            .where(SummaryItem.meeting_id.in_(meeting_ids))
            .distinct()
        ).all()
    )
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
                mode=m.mode,
                status=m.status.value,
                is_host=m.host_id == user.id,
                has_transcript=m.id in transcript_meeting_ids,
                has_summary=m.id in summary_meeting_ids,
                processing_status=_processing_status(
                    m,
                    has_transcript=m.id in transcript_meeting_ids,
                    has_summary=m.id in summary_meeting_ids,
                ),
                progress_stage=m.progress_stage,
                progress_pct=m.progress_pct,
                created_at=m.created_at,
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

    has_transcript = bool(
        db.scalar(
            select(exists().where(TranscriptSegment.meeting_id == meeting.id))
        )
    )
    has_summary = bool(
        db.scalar(select(exists().where(SummaryItem.meeting_id == meeting.id)))
    )

    return MeetingSummaryResponse(
        id=meeting.id,
        title=meeting.title,
        room_name=meeting.room_name,
        mode=meeting.mode,
        status=meeting.status.value,
        is_host=meeting.host_id == user.id,
        has_transcript=has_transcript,
        has_summary=has_summary,
        processing_status=_processing_status(
            meeting,
            has_transcript=has_transcript,
            has_summary=has_summary,
        ),
        progress_stage=meeting.progress_stage,
        progress_pct=meeting.progress_pct,
        created_at=meeting.created_at,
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
