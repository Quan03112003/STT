"""Nền ingestion cho Plan B: offline room, recording bền và Redis Stream PCM."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from src.core.exceptions import BadRequestError, ForbiddenError
from src.db.enums import MeetingStatus
from src.db.models import Meeting, User
from src.models.meeting import OfflineLiveTranscriptResponse, OfflineLiveTranscriptSegment
from src.queue import get_redis
from src.services import meeting_service

OFFLINE_ROOT = Path("data/offline_meeting_chunks")
STREAM_MAXLEN = 7_200
MAX_BACKLOG_CHUNKS = 180


def create_offline_meeting(db: Session, user: User, title: str | None):
    """Reuse Meeting lifecycle, nhưng không cấp LiveKit/invite cho offline mode."""
    result = meeting_service.create_meeting(db, user, title or f"Họp offline của {user.full_name}", None)
    meeting = db.get(Meeting, result.id)
    assert meeting is not None
    meeting.mode = "offline"
    meeting.progress_stage = "Họp offline: sẵn sàng ghi âm từ microphone chung"
    meeting.progress_pct = 0
    db.commit()
    return meeting_service.get_meeting(db, user, meeting.id)


def _require_host_live(db: Session, user: User, meeting_id: uuid.UUID) -> Meeting:
    meeting = meeting_service._load_meeting(db, meeting_id)
    if meeting.mode != "offline":
        raise BadRequestError("Endpoint này chỉ dành cho họp offline")
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng offline được gửi audio")
    if meeting.status != MeetingStatus.LIVE or meeting.ended_at is not None:
        raise BadRequestError("Họp offline không còn đang ghi âm")
    return meeting


def ingest_recording_chunk(
    db: Session, user: User, meeting_id: uuid.UUID, *, sequence: int, payload: bytes
) -> None:
    """Nhánh archive: persist trước, AI hỏng vẫn không mất recording."""
    if sequence < 0 or not payload:
        raise BadRequestError("Chunk recording không hợp lệ")
    _require_host_live(db, user, meeting_id)
    folder = OFFLINE_ROOT / str(meeting_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sequence:08d}.webm"
    if not path.exists():
        path.write_bytes(payload)


def ingest_pcm_chunk(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    *,
    sequence: int,
    start_ms: int,
    end_ms: int,
    sample_rate: int,
    pcm: bytes,
) -> str:
    """Nhánh AI: XADD idempotency do consumer kiểm sequence, không dùng RQ per chunk."""
    if sequence < 0 or start_ms < 0 or end_ms < start_ms or not 8_000 <= sample_rate <= 48_000:
        raise BadRequestError("Metadata PCM không hợp lệ")
    _require_host_live(db, user, meeting_id)
    redis = get_redis()
    stream_key = f"offline-meeting:{meeting_id}"
    state_key = f"{stream_key}:state"
    last_processed = int(redis.hget(state_key, "last_processed_sequence") or -1)
    if sequence - last_processed > MAX_BACKLOG_CHUNKS:
        raise BadRequestError("AI đang quá tải; hãy chờ worker xử lý backlog rồi thử lại")
    received_key = f"offline-meeting:{meeting_id}:received-sequences"
    if not redis.sadd(received_key, sequence):
        return "duplicate"
    try:
        stream_id = redis.xadd(
            stream_key,
            {
                "kind": "pcm",
                "sequence": str(sequence),
                "start_ms": str(start_ms),
                "end_ms": str(end_ms),
                "sample_rate": str(sample_rate),
                "received_at_ms": str(round(time.time() * 1000)),
                "pcm": pcm,
            },
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
        redis.hset(state_key, mapping={"last_received_sequence": sequence})
        return str(stream_id)
    except RedisError as exc:
        redis.srem(received_key, sequence)
        raise BadRequestError("Không gửi được PCM vào stream; recording vẫn đã được bảo toàn") from exc


def request_end(
    db: Session, user: User, meeting_id: uuid.UUID, *, final_sequence: int
):
    """Gửi END marker; Meeting chỉ thành ENDED sau khi worker qua đủ barrier."""
    if final_sequence < -1:
        raise BadRequestError("Final sequence không hợp lệ")
    meeting = _require_host_live(db, user, meeting_id)
    redis = get_redis()
    received_key = f"offline-meeting:{meeting_id}:received-sequences"
    missing = [
        sequence
        for sequence in range(final_sequence + 1)
        if not redis.sismember(received_key, sequence)
    ]
    if missing:
        preview = ", ".join(str(value) for value in missing[:10])
        raise BadRequestError(f"Thiếu PCM sequence: {preview}; chưa thể kết thúc an toàn")
    try:
        redis.xadd(
            f"offline-meeting:{meeting_id}",
            {"kind": "end", "final_sequence": str(final_sequence)},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
    except RedisError as exc:
        raise BadRequestError("Không gửi được END marker; hãy thử lại") from exc
    meeting.progress_stage = "Đang chốt đoạn cuối và nhãn người nói"
    meeting.progress_pct = 95
    meeting.ended_at = meeting_service._now()
    db.commit()
    return meeting_service.get_meeting(db, user, meeting_id)


def get_live_transcript(db: Session, user: User, meeting_id: uuid.UUID) -> OfflineLiveTranscriptResponse:
    meeting = meeting_service._load_meeting(db, meeting_id)
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng offline được xem transcript trực tiếp")
    if meeting.mode != "offline":
        raise BadRequestError("Đây không phải cuộc họp offline")
    redis = get_redis()
    stream_key = f"offline-meeting:{meeting_id}"
    state = redis.hgetall(f"{stream_key}:state")
    rows: list[dict] = []
    for raw in redis.hgetall(f"{stream_key}:segments").values():
        rows.extend(json.loads(raw))
    rows.sort(key=lambda row: (row["start_ms"], row["end_ms"]))
    unique_rows: list[dict] = []
    seen_rows: set[tuple[int, int, str]] = set()
    for row in rows:
        signature = (
            int(row["start_ms"]),
            int(row["end_ms"]),
            " ".join(str(row["text"]).casefold().split()),
        )
        if signature in seen_rows:
            continue
        seen_rows.add(signature)
        unique_rows.append(row)
    rows = unique_rows
    received = int(state.get(b"last_received_sequence", -1))
    processed = int(state.get(b"last_processed_sequence", -1))
    return OfflineLiveTranscriptResponse(
        meeting_id=meeting_id,
        status="ready" if state.get(b"transcript_ready") == b"1" else "live",
        last_received_sequence=received,
        last_processed_sequence=processed,
        lag_chunks=max(0, received - processed),
        last_error=(state.get(b"last_error") or b"").decode() or None,
        segments=[OfflineLiveTranscriptSegment(**row) for row in rows],
    )
