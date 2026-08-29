"""Small Redis-backed run registry for exact, race-safe AI cancellation.

Redis is already the durable handoff for RQ. Keeping operation identity here avoids a
database migration while making the state visible to every API and worker process.
"""

from __future__ import annotations

import contextlib
import contextvars
import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

from redis import Redis
from redis.exceptions import RedisError

from src.models.operation import (
    OperationSourceType,
    OperationStateResponse,
    OperationStatus,
    OperationType,
)
from src.queue import get_redis

logger = logging.getLogger(__name__)

TTL_SECONDS = 7 * 24 * 60 * 60
_RUN_PREFIX = "ai-operation:run:"
_CURRENT_PREFIX = "ai-operation:current:"
_CURRENT_SOURCE_PREFIX = "ai-operation:current-source:"
_LOCK_PREFIX = "ai-operation:commit-lock:"
_current_run: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ai_operation_run_id", default=None
)


class OperationCanceled(RuntimeError):  # noqa: N818 - product state, not an error outcome
    """The run was canceled or superseded; its output must be discarded."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _run_key(run_id: uuid.UUID | str) -> str:
    return f"{_RUN_PREFIX}{run_id}"


def _current_key(
    source_type: OperationSourceType | str,
    source_id: uuid.UUID | str,
    operation_type: OperationType | str,
) -> str:
    return f"{_CURRENT_PREFIX}{source_type}:{source_id}:{operation_type}"


def _current_source_key(source_type: OperationSourceType | str, source_id: uuid.UUID | str) -> str:
    return f"{_CURRENT_SOURCE_PREFIX}{source_type}:{source_id}"


def _decode(raw: dict[bytes, bytes]) -> dict[str, str]:
    return {key.decode(): value.decode() for key, value in raw.items()}


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _to_response(data: dict[str, str]) -> OperationStateResponse:
    return OperationStateResponse(
        run_id=uuid.UUID(data["run_id"]),
        operation_type=OperationType(data["operation_type"]),
        source_type=OperationSourceType(data["source_type"]),
        source_id=uuid.UUID(data["source_id"]),
        status=OperationStatus(data["status"]),
        rq_job_id=data.get("rq_job_id") or None,
        modal_call_id=data.get("modal_call_id") or None,
        progress_stage=data.get("progress_stage") or None,
        cancel_requested_at=_parse_time(data.get("cancel_requested_at")),
        started_at=_parse_time(data.get("started_at")),
        finished_at=_parse_time(data.get("finished_at")),
    )


def get_operation(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> OperationStateResponse | None:
    conn = redis or get_redis()
    raw = conn.hgetall(_run_key(run_id))
    return _to_response(_decode(raw)) if raw else None


def operation_user_id(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> uuid.UUID | None:
    conn = redis or get_redis()
    raw = conn.hget(_run_key(run_id), "user_id")
    if not raw:
        return None
    value = raw.decode() if isinstance(raw, bytes) else str(raw)
    return uuid.UUID(value)


def get_current_operation(
    source_type: OperationSourceType,
    source_id: uuid.UUID,
    operation_type: OperationType,
    *,
    redis: Redis | None = None,
) -> OperationStateResponse | None:
    conn = redis or get_redis()
    try:
        raw_run_id = conn.get(_current_key(source_type, source_id, operation_type))
    except RedisError:
        # Đây là metadata bổ sung cho response đọc. Redis/RQ không sẵn sàng không được
        # làm hỏng việc xem transcript/summary ổn định đã lưu trong Postgres.
        logger.warning("Không đọc được current AI operation từ Redis", exc_info=True)
        return None
    if not raw_run_id:
        return None
    run_id = raw_run_id.decode() if isinstance(raw_run_id, bytes) else str(raw_run_id)
    return get_operation(run_id, redis=conn)


def get_current_source_operation(
    source_type: OperationSourceType,
    source_id: uuid.UUID,
    *,
    redis: Redis | None = None,
) -> OperationStateResponse | None:
    conn = redis or get_redis()
    try:
        raw_run_id = conn.get(_current_source_key(source_type, source_id))
    except RedisError:
        logger.warning("Không đọc được current source operation từ Redis", exc_info=True)
        return None
    if not raw_run_id:
        return None
    run_id = raw_run_id.decode() if isinstance(raw_run_id, bytes) else str(raw_run_id)
    return get_operation(run_id, redis=conn)


def create_operation(
    *,
    operation_type: OperationType,
    source_type: OperationSourceType,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
    progress_stage: str,
    redis: Redis | None = None,
) -> OperationStateResponse:
    conn = redis or get_redis()
    current = get_current_operation(source_type, source_id, operation_type, redis=conn)
    if current and current.status in {
        OperationStatus.QUEUED,
        OperationStatus.RUNNING,
        OperationStatus.CANCEL_REQUESTED,
    }:
        return current

    run_id = uuid.uuid4()
    now = _now()
    data = {
        "run_id": str(run_id),
        "operation_type": operation_type.value,
        "source_type": source_type.value,
        "source_id": str(source_id),
        "user_id": str(user_id),
        "status": OperationStatus.QUEUED.value,
        "progress_stage": progress_stage,
        "created_at": now,
        "rq_job_id": "",
        "modal_call_id": "",
        "cancel_requested_at": "",
        "started_at": "",
        "finished_at": "",
    }
    current_key = _current_key(source_type, source_id, operation_type)
    current_source_key = _current_source_key(source_type, source_id)
    with conn.pipeline() as pipe:
        pipe.hset(_run_key(run_id), mapping=data)
        pipe.expire(_run_key(run_id), TTL_SECONDS)
        pipe.set(current_key, str(run_id), ex=TTL_SECONDS)
        pipe.set(current_source_key, str(run_id), ex=TTL_SECONDS)
        pipe.execute()
    return _to_response(data)


def attach_rq_job(run_id: uuid.UUID | str, rq_job_id: str, *, redis: Redis | None = None) -> None:
    conn = redis or get_redis()
    conn.hset(_run_key(run_id), mapping={"rq_job_id": rq_job_id})
    conn.expire(_run_key(run_id), TTL_SECONDS)


def attach_modal_call(
    run_id: uuid.UUID | str, modal_call_id: str, *, redis: Redis | None = None
) -> bool:
    """Attach exact child call; false means cancel won the race before launch finished."""
    conn = redis or get_redis()
    state = get_operation(run_id, redis=conn)
    if state is None or state.status not in {OperationStatus.QUEUED, OperationStatus.RUNNING}:
        return False
    conn.hset(_run_key(run_id), mapping={"modal_call_id": modal_call_id})
    logger.info(
        "MODAL_CALL_ATTACHED operation_run_id=%s operation_type=%s source_id=%s modal_call_id=%s",
        run_id,
        state.operation_type,
        state.source_id,
        modal_call_id,
    )
    return True


def clear_modal_call(run_id: uuid.UUID | str, modal_call_id: str, *, redis: Redis | None = None) -> None:
    conn = redis or get_redis()
    state = get_operation(run_id, redis=conn)
    # Giữ exact call id cho cancellation endpoint nếu logical cancel vừa thắng race.
    # `mark_canceled` sẽ dọn field sau khi gửi lệnh cancel tới Modal.
    if state is not None and state.status in {
        OperationStatus.CANCEL_REQUESTED,
        OperationStatus.CANCELED,
    }:
        return
    raw = conn.hget(_run_key(run_id), "modal_call_id")
    current = raw.decode() if isinstance(raw, bytes) else (str(raw) if raw else "")
    if current == modal_call_id:
        conn.hset(_run_key(run_id), "modal_call_id", "")


def mark_running(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> None:
    conn = redis or get_redis()
    state = get_operation(run_id, redis=conn)
    if state is None:
        raise OperationCanceled(f"Operation {run_id} không còn tồn tại")
    if state.status in {OperationStatus.CANCEL_REQUESTED, OperationStatus.CANCELED}:
        raise OperationCanceled(f"Operation {run_id} đã bị huỷ")
    if state.status == OperationStatus.QUEUED:
        conn.hset(
            _run_key(run_id),
            mapping={"status": OperationStatus.RUNNING.value, "started_at": _now()},
        )


def set_progress(run_id: uuid.UUID | str, stage: str, *, redis: Redis | None = None) -> None:
    conn = redis or get_redis()
    conn.hset(_run_key(run_id), "progress_stage", stage)


def check_active(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> OperationStateResponse:
    conn = redis or get_redis()
    state = get_operation(run_id, redis=conn)
    if state is None:
        raise OperationCanceled(f"Operation {run_id} không còn tồn tại")
    current_raw = conn.get(_current_key(state.source_type, state.source_id, state.operation_type))
    current = current_raw.decode() if isinstance(current_raw, bytes) else str(current_raw or "")
    if current != str(state.run_id) or state.status in {
        OperationStatus.CANCEL_REQUESTED,
        OperationStatus.CANCELED,
        OperationStatus.FAILED,
    }:
        logger.info(
            "STALE_RESULT_DISCARDED operation_run_id=%s operation_type=%s source_id=%s status=%s",
            state.run_id,
            state.operation_type,
            state.source_id,
            state.status,
        )
        raise OperationCanceled(f"Operation {run_id} đã bị huỷ hoặc bị thay thế")
    return state


@contextlib.contextmanager
def completion_guard(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> Iterator[None]:
    """Serialize cancel vs authoritative DB commit for the final race window."""
    conn = redis or get_redis()
    lock = conn.lock(f"{_LOCK_PREFIX}{run_id}", timeout=30, blocking_timeout=10)
    if not lock.acquire(blocking=True):
        raise RuntimeError(f"Không lấy được completion lock cho operation {run_id}")
    try:
        check_active(run_id, redis=conn)
        yield
    finally:
        lock.release()


def mark_succeeded(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> None:
    conn = redis or get_redis()
    state = check_active(run_id, redis=conn)
    conn.hset(
        _run_key(run_id),
        mapping={
            "status": OperationStatus.SUCCEEDED.value,
            "finished_at": _now(),
            "progress_stage": "",
            "modal_call_id": "",
        },
    )
    logger.info(
        "OPERATION_SUCCEEDED operation_run_id=%s operation_type=%s source_id=%s",
        run_id,
        state.operation_type,
        state.source_id,
    )


def mark_failed(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> None:
    conn = redis or get_redis()
    state = get_operation(run_id, redis=conn)
    if state is None or state.status in {OperationStatus.CANCELED, OperationStatus.CANCEL_REQUESTED}:
        return
    conn.hset(
        _run_key(run_id),
        mapping={"status": OperationStatus.FAILED.value, "finished_at": _now(), "modal_call_id": ""},
    )


def request_cancel(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> OperationStateResponse:
    conn = redis or get_redis()
    lock = conn.lock(f"{_LOCK_PREFIX}{run_id}", timeout=30, blocking_timeout=10)
    if not lock.acquire(blocking=True):
        raise RuntimeError(f"Không lấy được cancel lock cho operation {run_id}")
    try:
        state = get_operation(run_id, redis=conn)
        if state is None:
            raise KeyError(str(run_id))
        if state.status == OperationStatus.SUCCEEDED:
            logger.info(
                "OPERATION_ALREADY_COMPLETED operation_run_id=%s operation_type=%s source_id=%s",
                state.run_id,
                state.operation_type,
                state.source_id,
            )
            return state
        if state.status in {OperationStatus.CANCELED, OperationStatus.CANCEL_REQUESTED}:
            return state
        conn.hset(
            _run_key(run_id),
            mapping={
                "status": OperationStatus.CANCEL_REQUESTED.value,
                "cancel_requested_at": _now(),
                "progress_stage": "đang huỷ",
            },
        )
        logger.info(
            "CANCEL_REQUESTED operation_run_id=%s operation_type=%s source_id=%s rq_job_id=%s modal_call_id=%s",
            state.run_id,
            state.operation_type,
            state.source_id,
            state.rq_job_id,
            state.modal_call_id,
        )
        return get_operation(run_id, redis=conn)  # type: ignore[return-value]
    finally:
        lock.release()


def mark_canceled(run_id: uuid.UUID | str, *, redis: Redis | None = None) -> OperationStateResponse:
    conn = redis or get_redis()
    state = get_operation(run_id, redis=conn)
    if state is None:
        raise KeyError(str(run_id))
    if state.status == OperationStatus.SUCCEEDED:
        return state
    conn.hset(
        _run_key(run_id),
        mapping={
            "status": OperationStatus.CANCELED.value,
            "finished_at": _now(),
            "progress_stage": "",
            "modal_call_id": "",
        },
    )
    out = get_operation(run_id, redis=conn)
    assert out is not None
    logger.info(
        "CANCEL_CONFIRMED operation_run_id=%s operation_type=%s source_id=%s",
        out.run_id,
        out.operation_type,
        out.source_id,
    )
    return out


@contextlib.contextmanager
def operation_context(run_id: uuid.UUID | str | None) -> Iterator[None]:
    token = _current_run.set(str(run_id) if run_id else None)
    try:
        yield
    finally:
        _current_run.reset(token)


def current_run_id() -> str | None:
    return _current_run.get()
