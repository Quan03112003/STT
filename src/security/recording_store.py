"""Upload MP3 họp lên R2 (nếu cấu hình) + xóa file cũ. Không sửa meeting_service."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

from src.core.logging import get_logger
from src.security.paths import RECORDINGS_ROOT, parse_meeting_id, safe_meeting_dir

logger = get_logger(__name__)

RETENTION_DAYS = int(os.environ.get("MEETING_RECORDING_RETENTION_DAYS", "90"))


def r2_key_mix(meeting_id: uuid.UUID) -> str:
    return f"meetings/{meeting_id}/mix.mp3"


def r2_key_speaker(meeting_id: uuid.UUID, user_id: uuid.UUID) -> str:
    return f"meetings/{meeting_id}/speakers/{user_id}.mp3"


def r2_key_mix_webm(meeting_id: uuid.UUID) -> str:
    return f"meetings/{meeting_id}/mix.webm"


def r2_key_mix_segment(meeting_id: uuid.UUID, index: int) -> str:
    return f"meetings/{meeting_id}/mix-segments/{index:06d}.webm"


def _storage():
    try:
        from src.services.storage_service import StorageError, get_storage_service

        return get_storage_service(), StorageError
    except Exception:
        return None, Exception


def upload_local_mp3(local_path: Path, object_key: str) -> None:
    if not local_path.is_file():
        return
    client, err_type = _storage()
    if client is None:
        return
    try:
        client.upload_file(
            file_obj=BytesIO(local_path.read_bytes()),
            object_key=object_key,
            content_type="audio/mpeg",
        )
    except err_type:
        logger.warning("R2 upload skipped key=%s", object_key)


def upload_bytes(content: bytes, object_key: str, content_type: str) -> bool | None:
    """Return True for verified handoff, None when R2 is intentionally unconfigured."""
    client, err_type = _storage()
    if client is None:
        return None
    try:
        client.upload_file(
            file_obj=BytesIO(content),
            object_key=object_key,
            content_type=content_type,
        )
        return True
    except err_type:
        logger.exception("R2 upload failed key=%s", object_key)
        return False


def download_bytes(object_key: str) -> bytes | None:
    client, err_type = _storage()
    if client is None:
        return None
    try:
        return client.download_file(object_key)
    except err_type:
        logger.warning("R2 download failed key=%s", object_key)
        return None


def presigned_url(object_key: str) -> str | None:
    client, err_type = _storage()
    if client is None:
        return None
    try:
        return client.create_download_url(object_key)
    except err_type:
        return None


def download_to_local(object_key: str, dest: Path) -> bool:
    client, err_type = _storage()
    if client is None:
        return False
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(client.download_file(object_key))
        return dest.is_file()
    except err_type:
        return False


def purge_older_than(days: int | None = None, *, now: datetime | None = None) -> int:
    """Xóa MP3 local quá hạn. Giữ tóm tắt/fact trên DB. Trả số file đã xóa."""
    limit_days = RETENTION_DAYS if days is None else days
    cutoff = (now or datetime.now(UTC)) - timedelta(days=limit_days)
    cutoff_ts = cutoff.timestamp()
    root = RECORDINGS_ROOT
    if not root.is_dir():
        return 0
    removed = 0
    client, err_type = _storage()
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".mp3", ".webm"}:
            continue
        try:
            if path.stat().st_mtime >= cutoff_ts:
                continue
            parts = path.relative_to(root).parts
            if parts:
                mid = parse_meeting_id(parts[0])
                if client is not None:
                    key = (
                        r2_key_mix(mid)
                        if path.name == "mix.mp3"
                        else r2_key_speaker(mid, parse_meeting_id(path.stem))
                    )
                    try:
                        client.delete_file(key)
                    except err_type:
                        pass
            path.unlink(missing_ok=True)
            removed += 1
        except Exception:
            logger.warning("retention skip %s", path)
    return removed


def after_mix_saved(meeting_id: uuid.UUID, local_path: str | Path) -> None:
    path = Path(local_path)
    upload_local_mp3(path, r2_key_mix(parse_meeting_id(meeting_id)))


def after_speaker_saved(meeting_id: uuid.UUID, user_id: uuid.UUID, local_path: Path) -> None:
    upload_local_mp3(local_path, r2_key_speaker(parse_meeting_id(meeting_id), parse_meeting_id(user_id)))
    _ = safe_meeting_dir(meeting_id)
