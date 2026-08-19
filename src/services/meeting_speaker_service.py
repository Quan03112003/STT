"""Ghi âm MP3 theo từng người tham gia cuộc họp (1 user = 1 file)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from src.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from src.core.logging import get_logger
from src.db.models import User
from src.models.meeting import MeetingSpeakerRecordingItem
from src.services import meeting_service, meeting_transcript_service

logger = get_logger(__name__)

SPEAKERS_ROOT = Path("data/meeting_recordings")
_DURATION_RE = re.compile(r"Duration: (\d+):(\d+):(\d+)\.(\d+)")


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


def _meta_path(meeting_id: uuid.UUID, user_id: uuid.UUID) -> Path:
    return _speaker_dir(meeting_id) / f"{user_id}.json"


def _require_member(db: Session, user: User, meeting_id: uuid.UUID):
    meeting = meeting_service._load_meeting(db, meeting_id)
    is_member = meeting.host_id == user.id or any(p.user_id == user.id for p in meeting.participants)
    if not is_member:
        raise ForbiddenError("Bạn không có quyền với cuộc họp này")
    return meeting


def _duration_ms(path: Path) -> int:
    ffmpeg = _ffmpeg_exe()
    if not ffmpeg or not path.is_file():
        return 0
    result = subprocess.run(
        [ffmpeg, "-i", str(path), "-f", "null", "-"],
        capture_output=True,
        check=False,
    )
    text = (result.stderr or b"").decode("utf-8", errors="ignore")
    match = _DURATION_RE.search(text)
    if not match:
        return 0
    hours, minutes, seconds, frac = match.groups()
    millis = int((frac + "000")[:3])
    return ((int(hours) * 3600 + int(minutes) * 60 + int(seconds)) * 1000) + millis


def _write_mp3(audio_bytes: bytes, dest: Path, filename: str | None) -> None:
    """Luôn ghi MP3. WebM từ MediaRecorder được convert bằng ffmpeg (không fallback webm)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    suffix = (Path(filename or "speaker.webm").suffix or ".webm").lower()
    if suffix == ".mp3":
        dest.write_bytes(audio_bytes)
        dest.with_suffix(".webm").unlink(missing_ok=True)
        return

    ffmpeg = _ffmpeg_exe()
    if not ffmpeg:
        raise BadRequestError("Thiếu ffmpeg — không convert được sang MP3")

    tmp_dir = Path(tempfile.mkdtemp(prefix="spk-"))
    src = tmp_dir / f"in{suffix}"
    src.write_bytes(audio_bytes)
    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-y",
                "-fflags",
                "+genpts",
                "-i",
                str(src),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "44100",
                "-c:a",
                "libmp3lame",
                "-q:a",
                "4",
                str(dest),
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode != 0 or not dest.is_file() or dest.stat().st_size < 64:
            err = (result.stderr or b"").decode("utf-8", errors="ignore")[-400:]
            dest.unlink(missing_ok=True)
            raise BadRequestError(f"Không convert được audio sang MP3: {err or 'ffmpeg failed'}")
        dest.with_suffix(".webm").unlink(missing_ok=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _load_meta(meeting_id: uuid.UUID, user_id: uuid.UUID) -> tuple[int, int]:
    path = _meta_path(meeting_id, user_id)
    if not path.is_file():
        return 0, 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data.get("start_ms") or 0), int(data.get("end_ms") or 0)
    except (OSError, ValueError, TypeError):
        return 0, 0


def _load_recording_anchor(meeting_id: uuid.UUID, user_id: uuid.UUID) -> int | None:
    path = _meta_path(meeting_id, user_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        value = data.get("anchor_ms")
        return int(value) if value is not None else None
    except (OSError, ValueError, TypeError):
        return None


def _write_meta(
    meeting_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    start_ms: int,
    end_ms: int,
    segments: list[dict[str, object]],
) -> None:
    # Chỉ lưu mốc thời gian; transcript đã có nguồn sự thật trong DB, không nhân bản vào JSON.
    _ = segments
    payload = {
        "user_id": str(user_id),
        "anchor_ms": start_ms,
        "start_ms": start_ms,
        "end_ms": end_ms,
    }
    path = _meta_path(meeting_id, user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def create_recording_anchor(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    *,
    now_server: datetime | None = None,
) -> int:
    """Chốt offset bằng đồng hồ server ngay khi client bắt đầu MediaRecorder."""
    meeting = _require_member(db, user, meeting_id)
    if meeting.started_at is None:
        raise BadRequestError("Cuộc họp chưa bắt đầu")

    started_at = meeting.started_at
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    current = now_server or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    anchor_ms = max(0, int((current - started_at).total_seconds() * 1000))
    _write_meta(
        meeting_id,
        user.id,
        start_ms=anchor_ms,
        end_ms=anchor_ms,
        segments=[],
    )
    return anchor_ms


def _to_item(
    meeting,
    speaker: User,
    path: Path,
    *,
    start_ms: int,
    end_ms: int,
) -> MeetingSpeakerRecordingItem:
    return MeetingSpeakerRecordingItem(
        user_id=speaker.id,
        full_name=speaker.full_name,
        is_host=meeting.host_id == speaker.id,
        download_url=f"/api/v1/meetings/{meeting.id}/speakers/{speaker.id}/audio",
        file_size_bytes=path.stat().st_size if path.is_file() else None,
        filename=path.name,
        start_ms=start_ms,
        end_ms=end_ms,
    )


def save_speaker_mp3(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    audio_bytes: bytes,
    *,
    filename: str | None = None,
    offset_ms: int | None = None,
) -> MeetingSpeakerRecordingItem:
    """Lưu/ghi đè MP3 mic của user hiện tại, rồi STT để có start_ms/end_ms."""
    meeting = _require_member(db, user, meeting_id)
    if not audio_bytes:
        raise BadRequestError("File audio trống")
    if offset_ms is not None and offset_ms < 0:
        raise BadRequestError("offset_ms phải >= 0")

    mp3_path = speaker_mp3_path(meeting_id, user.id)
    _write_mp3(audio_bytes, mp3_path, filename)

    duration_ms = _duration_ms(mp3_path)
    anchor_ms = _load_recording_anchor(meeting_id, user.id)
    start_ms = anchor_ms if anchor_ms is not None else (offset_ms or 0)
    end_ms = start_ms + max(duration_ms, 0)
    segments: list[dict[str, object]] = []
    try:
        segments = meeting_transcript_service.ingest_speaker_audio_from_path(
            db,
            user,
            meeting_id,
            mp3_path,
            offset_ms=start_ms,
        )
        if segments:
            end_ms = max(end_ms, max(int(s["end_ms"]) for s in segments))
    except Exception:
        logger.exception("STT speaker mp3 failed meeting=%s user=%s", meeting_id, user.id)

    _write_meta(meeting_id, user.id, start_ms=start_ms, end_ms=end_ms, segments=segments)
    return _to_item(meeting, user, mp3_path, start_ms=start_ms, end_ms=end_ms)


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
    seen: set[uuid.UUID] = set()
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in {".mp3", ".webm"}:
            continue
        try:
            uid = uuid.UUID(path.stem)
        except ValueError:
            continue
        if uid in seen:
            continue
        speaker = db.get(User, uid)
        if speaker is None:
            continue
        seen.add(uid)
        mp3 = speaker_mp3_path(meeting_id, uid)
        file_path = mp3 if mp3.is_file() else path
        start_ms, end_ms = _load_meta(meeting_id, uid)
        if end_ms <= start_ms and file_path.suffix.lower() == ".mp3":
            end_ms = start_ms + _duration_ms(file_path)
        items.append(_to_item(meeting, speaker, file_path, start_ms=start_ms, end_ms=end_ms))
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
    if webm.is_file() and (not mp3.is_file() or mp3.stat().st_size < 64):
        _write_mp3(webm.read_bytes(), mp3, filename=webm.name)
        webm.unlink(missing_ok=True)
    if mp3.is_file():
        return mp3
    if webm.is_file():
        raise BadRequestError("File vẫn là WebM và không convert được sang MP3")
    raise NotFoundError("Chưa có file ghi âm của người này")
