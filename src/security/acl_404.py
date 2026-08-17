"""Đổi 403 'không có quyền cuộc họp' thành 404 — không lộ ID phòng."""

from __future__ import annotations

from src.core.exceptions import ForbiddenError, NotFoundError

_OUTSIDER = (
    "không có quyền với cuộc họp",
    "không có quyền xem transcript",
    "không có quyền xem cuộc họp",
    "không có quyền tải ghi âm",
    "không có quyền xóa ghi âm",
)


def raise_not_found_if_outsider(exc: ForbiddenError) -> None:
    msg = str(exc).lower()
    if any(p in msg for p in _OUTSIDER):
        raise NotFoundError("Không tìm thấy cuộc họp") from exc
    raise exc


def wrap_member_check(fn):
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ForbiddenError as exc:
            raise_not_found_if_outsider(exc)

    return wrapped
