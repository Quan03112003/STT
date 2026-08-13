"""Ghi âm MP3 theo từng người tham gia cuộc họp (1 user = 1 file)."""

from __future__ import annotations

import subprocess
import tempfile
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from src.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from src.core.logging import get_logger
from src.db.models import User
from src.models.meeting import MeetingSpeakerRecordingItem
from src.services import meeting_service

logger = get_logger(__name__)

SPEAKERS_ROOT = Path("data/meeting_recordings")


def _ffmpeg_exe() -> str | None:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _speaker_dir(meeting_id: uuid.UUID) -> Path:
    return SPEAKERS_ROOT / str(meeting_id) / "speakers"


def speaker_mp3_path(meeting_id: uuid.UUID, user_id: uuid.UUID) -> Path:
    return _speaker_dir(meeting_id) / f"{user_id}.mp3"


def _require_member(db: Session, user: User, meeting_id: uuid.UUID):
    meeting = meeting_service._load_meeting(db, meeting_id)
    is_member = meeting.host_id == user.id or any(p.user_id == user.id for p in meeting.participants)
    if not is_member:
        raise ForbiddenError("Bạn không có quyền với cuộc họp này")
    return meeting


def save_speaker_mp3(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    audio_bytes: bytes,
    *,
    filename: str | None = None,
) -> MeetingSpeakerRecordingItem:
    """Lưu/ghi đè MP3 mic của user hiện tại cho cuộc họp."""
    meeting = _require_member(db, user, meeting_id)
    if not audio_bytes:
        raise BadRequestError("File audio trống")

    out_dir = _speaker_dir(meeting_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    mp3_path = speaker_mp3_path(meeting_id, user.id)
    ffmpeg = _ffmpeg_exe()
    suffix = Path(filename or "speaker.webm").suffix or ".webm"

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = Path(tmp.name)

    try:
        saved = False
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
            saved = result.returncode == 0 and mp3_path.is_file()
            if not saved:
                logger.warning(
                    "ffmpeg speaker mp3 failed: %s",
                    (result.stderr[-400:] if result.stderr else b"").decode("utf-8", errors="ignore"),
                )
        if not saved:
            # Fallback webm nếu không convert được
            fallback = out_dir / f"{user.id}.webm"
            fallback.write_bytes(audio_bytes)
            path = fallback
        else:
            path = mp3_path
    finally:
        tmp_path.unlink(missing_ok=True)

    return MeetingSpeakerRecordingItem(
        user_id=user.id,
        full_name=user.full_name,
        is_host=meeting.host_id == user.id,
        download_url=f"/api/v1/meetings/{meeting_id}/speakers/{user.id}/audio",
        file_size_bytes=path.stat().st_size if path.is_file() else None,
        filename=path.name,
    )


def list_speaker_recordings(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
) -> list[MeetingSpeakerRecordingItem]:
    meeting = _require_member(db, user, meeting_id)
    folder = _speaker_dir(meeting_id)
    if not folder.is_dir():
        return []

    items: list[MeetingSpeakerRecordingItem] = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in {".mp3", ".webm"}:
            continue
        try:
            uid = uuid.UUID(path.stem)
        except ValueError:
            continue
        speaker = db.get(User, uid)
        if speaker is None:
            continue
        items.append(
            MeetingSpeakerRecordingItem(
                user_id=uid,
                full_name=speaker.full_name,
                is_host=meeting.host_id == uid,
                download_url=f"/api/v1/meetings/{meeting_id}/speakers/{uid}/audio",
                file_size_bytes=path.stat().st_size,
                filename=path.name,
            )
        )
    return items


def get_speaker_recording_path(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    speaker_user_id: uuid.UUID,
) -> Path:
    _require_member(db, user, meeting_id)
    mp3 = speaker_mp3_path(meeting_id, speaker_user_id)
    webm = _speaker_dir(meeting_id) / f"{speaker_user_id}.webm"
    if mp3.is_file():
        return mp3
    if webm.is_file():
        return webm
    raise NotFoundError("Chưa có file ghi âm của người này")
