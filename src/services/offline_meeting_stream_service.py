"""Nền ingestion cho Plan B: offline room, recording bền và Redis Stream PCM."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from redis.exceptions import RedisError
from rq import Retry
from rq.exceptions import InvalidJobOperation
from rq.job import Job
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import BadRequestError, ExternalServiceError, ForbiddenError
from src.db.enums import MeetingStatus
from src.db.models import Meeting, User
from src.models.meeting import OfflineLiveTranscriptResponse, OfflineLiveTranscriptSegment
from src.queue import get_queue, get_redis
from src.services import meeting_service, meeting_stream_service
from src.services.meeting_finalization_service import finalize_meeting_job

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
    """Use the leader's durable segment path and background canonical batches."""
    if sequence < 0 or not payload:
        raise BadRequestError("Chunk recording không hợp lệ")
    _require_host_live(db, user, meeting_id)
    meeting_stream_service.save_recording_segment(meeting_id, sequence, payload)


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
    """Compatibility ACK for old clients; canonical AI now reads durable WebM batches."""
    if sequence < 0 or start_ms < 0 or end_ms < start_ms or not 8_000 <= sample_rate <= 48_000:
        raise BadRequestError("Metadata PCM không hợp lệ")
    _require_host_live(db, user, meeting_id)
    _ = pcm
    return "canonical-recording"


def _ingest_pcm_chunk_legacy(
    meeting_id: uuid.UUID,
    *,
    sequence: int,
    start_ms: int,
    end_ms: int,
    sample_rate: int,
    pcm: bytes,
) -> str:
    """Legacy Redis ingestion retained only for recovery tooling, not normal Plan B."""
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
    """End Offline Room and enqueue the leader's tail-only canonical finalizer."""
    if final_sequence < -1:
        raise BadRequestError("Final sequence không hợp lệ")
    meeting = meeting_service._load_meeting(db, meeting_id)
    if meeting.mode != "offline":
        raise BadRequestError("Endpoint này chỉ dành cho họp offline")
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng offline được kết thúc cuộc họp")
    if (
        meeting.status == MeetingStatus.ENDED
        and meeting.rq_job_id
        and meeting.progress_stage != "failed_finalization"
    ):
        return meeting_service.get_meeting(db, user, meeting_id)

    expected_segments = final_sequence + 1
    segment_dir = (
        Path(meeting_stream_service.RECORDING_SEGMENTS_DIR)
        / str(meeting_id)
        / "segments"
    )
    missing = [
        index
        for index in range(expected_segments)
        if not (segment_dir / f"{index:06d}.webm").is_file()
    ]
    if missing:
        preview = ", ".join(str(value) for value in missing[:10])
        raise BadRequestError(f"Thiếu recording segment: {preview}; chưa thể kết thúc an toàn")

    if meeting.status != MeetingStatus.ENDED:
        meeting_service.end_meeting(db, user, meeting_id, None, None)
        meeting = meeting_service._load_meeting(db, meeting_id)

    if meeting.rq_job_id and meeting.progress_stage != "failed_finalization":
        return meeting_service.get_meeting(db, user, meeting_id)

    job_id = (
        f"meeting-finalize-{meeting_id}"
        if not meeting.rq_job_id
        else f"meeting-finalize-{meeting_id}-{uuid.uuid4().hex[:8]}"
    )
    try:
        job = get_queue().enqueue(
            finalize_meeting_job,
            meeting_id,
            expected_segments,
            job_id=job_id,
            retry=Retry(max=get_settings().rq_max_retry, interval=[30, 120]),
        )
    except InvalidJobOperation:
        job = Job.fetch(job_id, connection=get_queue().connection)
    except RedisError as exc:
        meeting.progress_stage = "failed_queue"
        meeting.progress_pct = None
        db.commit()
        raise ExternalServiceError(
            "Hàng đợi hoàn tất cuộc họp chưa sẵn sàng. Vui lòng thử lại."
        ) from exc

    meeting.rq_job_id = job.id
    meeting.progress_stage = "queued"
    meeting.progress_pct = 0
    db.commit()
    return meeting_service.get_meeting(db, user, meeting_id)


def get_live_transcript(db: Session, user: User, meeting_id: uuid.UUID) -> OfflineLiveTranscriptResponse:
    meeting = meeting_service._load_meeting(db, meeting_id)
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng offline được xem transcript trực tiếp")
    if meeting.mode != "offline":
        raise BadRequestError("Đây không phải cuộc họp offline")
    from src.services.meeting_canonical_batch_service import (
        get_incremental_transcript_rows,
    )

    redis = get_redis()
    state = redis.hgetall(f"meeting:{meeting_id}:canonical:state")
    rows = get_incremental_transcript_rows(meeting_id)
    received = meeting_stream_service.count_recording_segments(meeting_id) - 1
    completed_ms = int(state.get(b"completed_audio_ms", 0))
    processed = min(received, max(-1, completed_ms // 1000 - 1))
    last_error_raw = state.get(b"last_error") or b""
    return OfflineLiveTranscriptResponse(
        meeting_id=meeting_id,
        status="ready" if meeting.progress_stage == "transcript_ready" else "live",
        last_received_sequence=received,
        last_processed_sequence=processed,
        lag_chunks=max(0, received - processed),
        last_error=last_error_raw.decode() or None,
        segments=[OfflineLiveTranscriptSegment(**row) for row in rows],
    )
