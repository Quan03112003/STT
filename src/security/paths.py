"""Chặn path traversal khi ghép thư mục ghi âm họp."""

from __future__ import annotations

import uuid
from pathlib import Path

from src.core.exceptions import NotFoundError

RECORDINGS_ROOT = Path("data/meeting_recordings")


def parse_meeting_id(value: object) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise NotFoundError("Không tìm thấy cuộc họp") from exc


def safe_meeting_dir(meeting_id: object, root: Path | None = None) -> Path:
    mid = parse_meeting_id(meeting_id)
    base = (root or RECORDINGS_ROOT).resolve()
    path = (base / str(mid)).resolve()
    if path != base and base not in path.parents:
        raise NotFoundError("Không tìm thấy cuộc họp")
    return path


def assert_under_recordings(path: Path, root: Path | None = None) -> Path:
    base = (root or RECORDINGS_ROOT).resolve()
    resolved = path.resolve()
    if resolved != base and base not in resolved.parents:
        raise NotFoundError("Không tìm thấy cuộc họp")
    return resolved
