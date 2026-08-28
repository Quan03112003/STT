"""Business logic xử lý Redis Streams & Ingestion cho Online Meeting Streaming STT."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Uuid, column, select, table
from sqlalchemy.orm import Session

from src.core.exceptions import BadRequestError, NotFoundError
from src.core.logging import get_logger
from src.db.enums import MeetingStatus
from src.db.models import Meeting, MeetingParticipant, TranscriptSegment, User
from src.models.meeting_stream import (
    AudioChunkIngestResponse,
    AudioChunkPayload,
    EndStreamRequest,
    MeetingStreamStatusResponse,
    StreamingLatencyEvent,
    StreamParticipantStatus,
)
from src.queue import get_redis

logger = get_logger(__name__)

# `persons` là bảng legacy chưa có ORM model — TableClause read-only để resolve
# `speaker_person_id` từ `user_id` (Stage 5, PLAN A) mà không tạo migration mới.
_persons = table("persons", column("id", Uuid()), column("user_id", Uuid()))

STREAM_KEY_PATTERN = "meeting:{meeting_id}:participant:{participant_id}:audio"
META_KEY_PATTERN = "meeting:{meeting_id}:participant:{participant_id}:meta"
LIVE_TRANSCRIPT_KEY_PATTERN = "meeting:{meeting_id}:live_transcript"
LIVE_TRANSCRIPT_STATE_KEY_PATTERN = "meeting:{meeting_id}:live_transcript_state"
CONSUMER_GROUP_NAME = "stt_workers"

# Stage 8: Barrier drain-wait — sau khi host bấm END, chờ worker xử lý nốt các chunk
# còn lại (last_processed == final_sequence) trước khi commit transcript cuối.
STREAM_DRAIN_POLL_SECONDS = 0.5
STREAM_DRAIN_TIMEOUT_SECONDS = 20.0


def _now() -> datetime:
    return datetime.now(UTC)


def _get_stream_key(meeting_id: uuid.UUID, participant_id: uuid.UUID) -> str:
    return STREAM_KEY_PATTERN.format(meeting_id=meeting_id, participant_id=participant_id)


def _get_meta_key(meeting_id: uuid.UUID, participant_id: uuid.UUID) -> str:
    return META_KEY_PATTERN.format(meeting_id=meeting_id, participant_id=participant_id)


def _get_live_transcript_key(meeting_id: uuid.UUID) -> str:
    return LIVE_TRANSCRIPT_KEY_PATTERN.format(meeting_id=meeting_id)


def _get_live_transcript_state_key(meeting_id: uuid.UUID) -> str:
    return LIVE_TRANSCRIPT_STATE_KEY_PATTERN.format(meeting_id=meeting_id)


def _decode_live_transcript_item(raw: Any) -> dict[str, Any] | None:
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        item = json.loads(raw)
        return item if isinstance(item, dict) else None
    except (TypeError, ValueError, UnicodeDecodeError):
        return None


def _collapse_live_transcript_events(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gom NHIỀU revision của cùng một utterance về MỘT dòng, sắp theo thời điểm bắt đầu nói.

    Redis list là EVENT STREAM: 3 partial + 1 final của một lượt nói là bốn bản ghi. Nếu trả
    thẳng cho FE thì một câu nói hiện thành bốn dòng transcript.

    Luật: FINAL luôn thắng partial đến sau; revision nhỏ hơn hoặc bằng thì bỏ.
    Thứ tự là thời điểm BẮT ĐẦU NÓI, không phải thứ tự ASR trả kết quả — nếu không thì câu
    ở 00:03 nhận dạng xong muộn sẽ nhảy xuống dưới câu 00:21.
    """
    latest: dict[str, dict[str, Any]] = {}
    for item in items:
        identity = str(item.get("utterance_id") or item.get("id") or "")
        if not identity:
            continue
        current = latest.get(identity)
        incoming_revision = item.get("revision")
        current_revision = current.get("revision") if current else None
        if current and current.get("is_final") and not item.get("is_final"):
            continue
        if (
            current_revision is not None
            and incoming_revision is not None
            and int(incoming_revision) <= int(current_revision)
        ):
            continue
        latest[identity] = item

    def _order(item: dict[str, Any]) -> tuple[int, int, str, str]:
        speech_started = item.get("speech_started_at_ms")
        if speech_started is None:
            speech_started = item.get("utterance_started_at_ms")
        if speech_started is None:
            speech_started = item.get("start_ms", 0)
        return (
            int(speech_started or 0),
            int(item.get("utterance_sequence") or 0),
            str(item.get("speaker_user_id") or ""),
            str(item.get("utterance_id") or item.get("id") or ""),
        )

    return sorted(latest.values(), key=_order)


def ingest_audio_chunk(
    db: Session,
    meeting_id: uuid.UUID,
    payload: AudioChunkPayload,
    api_received_at_ms: int | None = None,
) -> AudioChunkIngestResponse:
    """Tiếp nhận chunk PCM 16kHz từ participant và ghi vào Redis Stream."""
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id))
    if not meeting:
        raise NotFoundError(f"Không tìm thấy cuộc họp {meeting_id}")
    if meeting.status != MeetingStatus.LIVE:
        raise BadRequestError("Phòng họp không trong trạng thái đang diễn ra (LIVE)")

    r = get_redis()
    stream_key = _get_stream_key(meeting_id, payload.participant_id)
    meta_key = _get_meta_key(meeting_id, payload.participant_id)

    # Đọc metadata sequence trước đó để chống lặp
    raw_meta = r.hgetall(meta_key)
    previous_session = raw_meta.get(b"stream_session_id", b"").decode() if raw_meta else ""
    retired_raw = raw_meta.get(b"retired_stream_sessions", b"[]") if raw_meta else b"[]"
    try:
        retired_sessions = set(json.loads(retired_raw.decode()))
    except (TypeError, ValueError, json.JSONDecodeError):
        retired_sessions = set()
    if payload.stream_session_id in retired_sessions:
        logger.info(
            "Bo qua stale capture session user=%s meeting=%s session=%s sequence=%s",
            payload.participant_id,
            meeting_id,
            payload.stream_session_id,
            payload.sequence,
        )
        return AudioChunkIngestResponse(
            status="duplicate",
            sequence=payload.sequence,
            received_at=_now(),
        )
    is_new_session = bool(previous_session and previous_session != payload.stream_session_id)
    last_seq = -1 if is_new_session else (
        int(raw_meta.get(b"last_received_sequence", -1)) if raw_meta else -1
    )

    if payload.sequence <= last_seq:
        logger.info(
            "Bo qua duplicate sequence %d (last_received=%d) user=%s meeting=%s",
            payload.sequence,
            last_seq,
            payload.participant_id,
            meeting_id,
        )
        return AudioChunkIngestResponse(
            status="duplicate",
            sequence=payload.sequence,
            received_at=_now(),
        )

    # Tạo consumer group nếu chưa tồn tại
    try:
        r.xgroup_create(stream_key, CONSUMER_GROUP_NAME, id="0", mkstream=True)
    except Exception:
        # Group đã tồn tại, bỏ qua
        pass

    # Ghi chunk vào Redis Stream
    latency_debug = os.getenv("STREAMING_LATENCY_DEBUG", "").lower() == "true"
    t3_api_received_ms = api_received_at_ms or int(time.time() * 1000)
    # T4 là thời điểm bắt đầu enqueue (đặt trước XADD để worker nhận được cùng message).
    t4_redis_enqueued_ms = int(time.time() * 1000)
    chunk_data = {
        "stream_session_id": payload.stream_session_id,
        "participant_id": str(payload.participant_id),
        "sequence": str(payload.sequence),
        "start_ms": str(payload.start_ms),
        "end_ms": str(payload.end_ms),
        "pcm_base64": payload.pcm_base64,
        "is_end": "0",
        "created_at": _now().isoformat(),
        "capture_started_at_ms": str(payload.capture_started_at_ms or "") if latency_debug else "",
        "chunk_ready_at_ms": str(payload.chunk_ready_at_ms or "") if latency_debug else "",
        "client_sent_at_ms": str(payload.client_sent_at_ms or ""),
        "api_received_at_ms": str(t3_api_received_ms) if latency_debug else "",
        "redis_enqueued_at_ms": str(t4_redis_enqueued_ms) if latency_debug else "",
    }
    r.xadd(stream_key, chunk_data)
    client_to_ingest_ms = None
    if payload.client_sent_at_ms:
        client_to_ingest_ms = max(0, int(time.time() * 1000) - payload.client_sent_at_ms)
    logger.info(
        "stream_stage=ingest meeting=%s user=%s session=%s seq=%d client_to_ingest_ms=%s",
        meeting_id,
        payload.participant_id,
        payload.stream_session_id,
        payload.sequence,
        client_to_ingest_ms,
    )
    if latency_debug:
        logger.info("stream_latency=%s", json.dumps({
            "stage": "T4_REDIS_ENQUEUED",
            "meeting_id": str(meeting_id),
            "participant_id": str(payload.participant_id),
            "stream_session_id": payload.stream_session_id,
            "sequence": payload.sequence,
            "t0_capture_started_ms": payload.capture_started_at_ms,
            "t1_chunk_ready_ms": payload.chunk_ready_at_ms,
            "t2_client_send_ms": payload.client_sent_at_ms,
            "t3_api_received_ms": t3_api_received_ms,
            "t4_redis_enqueued_ms": t4_redis_enqueued_ms,
        }, separators=(",", ":")))

    # Cập nhật metadata sequence
    metadata = {
        "stream_session_id": payload.stream_session_id,
        "last_received_sequence": str(payload.sequence),
        "is_ended": "0",
        "updated_at": _now().isoformat(),
    }
    if is_new_session:
        metadata["last_processed_sequence"] = "-1"
        retired_sessions.add(previous_session)
        metadata["retired_stream_sessions"] = json.dumps(
            sorted(retired_sessions)[-8:],
            separators=(",", ":"),
        )
    r.hset(meta_key, mapping=metadata)

    return AudioChunkIngestResponse(
        status="accepted",
        sequence=payload.sequence,
        received_at=_now(),
    )


def end_participant_stream(
    db: Session,
    meeting_id: uuid.UUID,
    request: EndStreamRequest,
) -> StreamParticipantStatus:
    """Đánh dấu kết thúc stream của participant và gửi marker END vào Redis Stream."""
    r = get_redis()
    stream_key = _get_stream_key(meeting_id, request.participant_id)
    meta_key = _get_meta_key(meeting_id, request.participant_id)

    current_meta = r.hgetall(meta_key)
    current_session = current_meta.get(b"stream_session_id", b"").decode() if current_meta else ""
    if request.stream_session_id and current_session and request.stream_session_id != current_session:
        # Cleanup async của một capture session cũ không được đóng session mới
        # vừa bắt đầu (hay gặp khi mute rồi unmute rất nhanh).
        user = db.scalar(select(User).where(User.id == request.participant_id))
        last_recv = int(current_meta.get(b"last_received_sequence", -1))
        last_proc = int(current_meta.get(b"last_processed_sequence", -1))
        return StreamParticipantStatus(
            participant_id=request.participant_id,
            participant_name=user.full_name if user else "Người dùng",
            stream_session_id=current_session,
            last_received_sequence=last_recv,
            last_processed_sequence=last_proc,
            is_ended=False,
            pending_chunks=max(0, last_recv - last_proc),
        )

    ending_session = request.stream_session_id or current_session
    end_marker_session = (
        current_meta.get(b"end_marker_session", b"").decode() if current_meta else ""
    )
    if ending_session and end_marker_session == ending_session:
        # END của CHÍNH phiên này đã ghi rồi -> không ghi marker thứ hai vào stream.
        user = db.scalar(select(User).where(User.id == request.participant_id))
        last_recv = int(current_meta.get(b"last_received_sequence", request.final_sequence))
        last_proc = int(current_meta.get(b"last_processed_sequence", -1))
        return StreamParticipantStatus(
            participant_id=request.participant_id,
            participant_name=user.full_name if user else "Người dùng",
            stream_session_id=current_session or ending_session,
            last_received_sequence=last_recv,
            last_processed_sequence=last_proc,
            is_ended=True,
            pending_chunks=max(0, last_recv - last_proc),
        )

    r.hset(meta_key, mapping={
        "is_ended": "1",
        "final_sequence": str(request.final_sequence),
        "end_marker_session": ending_session,
        "ended_at": _now().isoformat(),
    })

    # Ghi marker END vào stream. PHẢI kèm `stream_session_id`: worker dùng nó để bỏ marker
    # END của một capture session đã nghỉ hưu, thay vì chốt nhầm utterance của phiên hiện tại.
    r.xadd(stream_key, {
        "participant_id": str(request.participant_id),
        "stream_session_id": ending_session,
        "sequence": str(request.final_sequence),
        "is_end": "1",
        "created_at": _now().isoformat(),
    })

    user = db.scalar(select(User).where(User.id == request.participant_id))
    participant_name = user.full_name if user else "Người dùng"

    raw_meta = r.hgetall(meta_key)
    last_recv = int(raw_meta.get(b"last_received_sequence", request.final_sequence))
    last_proc = int(raw_meta.get(b"last_processed_sequence", -1))

    return StreamParticipantStatus(
        participant_id=request.participant_id,
        participant_name=participant_name,
        stream_session_id=raw_meta.get(b"stream_session_id", b"").decode() or None,
        last_received_sequence=last_recv,
        last_processed_sequence=last_proc,
        is_ended=True,
        pending_chunks=max(0, last_recv - last_proc),
    )


def get_stream_status(db: Session, meeting_id: uuid.UUID) -> MeetingStreamStatusResponse:
    """Lấy trạng thái tổng quan các stream audio trong cuộc họp."""
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id))
    if not meeting:
        raise NotFoundError(f"Không tìm thấy cuộc họp {meeting_id}")

    participants = db.scalars(
        select(MeetingParticipant).where(MeetingParticipant.meeting_id == meeting_id)
    ).all()

    r = get_redis()
    statuses: list[StreamParticipantStatus] = []
    all_ended = True

    for p in participants:
        user = db.scalar(select(User).where(User.id == p.user_id))
        meta_key = _get_meta_key(meeting_id, p.user_id)
        raw_meta = r.hgetall(meta_key)

        last_recv = int(raw_meta.get(b"last_received_sequence", -1)) if raw_meta else -1
        last_proc = int(raw_meta.get(b"last_processed_sequence", -1)) if raw_meta else -1
        is_ended = raw_meta.get(b"is_ended", b"0") == b"1" if raw_meta else False

        if not is_ended:
            all_ended = False

        pending = max(0, last_recv - last_proc)
        statuses.append(
            StreamParticipantStatus(
                participant_id=p.user_id,
                participant_name=user.full_name if user else "Thành viên",
                stream_session_id=raw_meta.get(b"stream_session_id", b"").decode() if raw_meta else None,
                last_received_sequence=last_recv,
                last_processed_sequence=last_proc,
                is_ended=is_ended,
                pending_chunks=pending,
            )
        )

    stage = "live"
    if all_ended and statuses:
        total_pending = sum(s.pending_chunks for s in statuses)
        stage = "transcript_ready" if total_pending == 0 else "flushing"

    return MeetingStreamStatusResponse(
        meeting_id=meeting_id,
        progress_stage=stage,
        participants=statuses,
    )


def publish_live_transcript(
    meeting_id: uuid.UUID,
    speaker_user_id: uuid.UUID,
    speaker_name: str,
    start_ms: int,
    end_ms: int,
    text: str,
    is_final: bool = False,
    utterance_id: str | None = None,
    timing: dict[str, Any] | None = None,
    display_state: str | None = None,
    stability: dict[str, Any] | None = None,
    stream_session_id: str | None = None,
    utterance_sequence: int | None = None,
    utterance_started_at_ms: int | None = None,
    speech_started_at_ms: int | None = None,
    revision: int | None = None,
) -> dict[str, Any]:
    """Đẩy live transcript fragment vào Redis List và Pub/Sub channel để UI realtime nhận được."""
    r = get_redis()
    item_timing = dict(timing or {})
    if os.getenv("STREAMING_LATENCY_DEBUG", "").lower() == "true":
        item_timing["t10_redis_publish_ms"] = int(time.time() * 1000)
    item_id = utterance_id or str(uuid.uuid4())
    state_key = _get_live_transcript_state_key(meeting_id)
    current = _decode_live_transcript_item(r.hget(state_key, item_id))
    current_revision = int(current.get("revision") or 0) if current else 0
    effective_revision = revision if revision is not None else current_revision + 1
    if current:
        # Đã chốt rồi thì partial đến trễ không được mở lại; revision cũ cũng không được
        # ghi đè bản mới hơn. Chặn ngay ở đây để cả lịch sử lẫn WebSocket đều nhất quán.
        current_terminal = bool(current.get("is_final") or current.get("display_state") == "idle")
        if current_terminal or effective_revision <= current_revision:
            logger.info(
                "stream_stt_trace=%s",
                json.dumps({
                    "event_type": "DROP_OLD_REVISION",
                    "meeting_id": str(meeting_id),
                    "participant_id": str(speaker_user_id),
                    "stream_session_id": stream_session_id,
                    "utterance_id": item_id,
                    "revision": effective_revision,
                }, separators=(",", ":")),
            )
            return current

    item = {
        "id": item_id,
        "utterance_id": utterance_id or item_id,
        "meeting_id": str(meeting_id),
        "speaker_user_id": str(speaker_user_id),
        "speaker_name": speaker_name,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "text": text,
        "is_final": is_final,
        "display_state": display_state or ("final" if is_final else "stable_partial"),
        "stability": dict(stability or {}),
        # Ordering metadata is independent from ASR completion/Redis append order.
        # Optional fields preserve compatibility with events already in Redis.
        "stream_session_id": stream_session_id,
        "utterance_sequence": utterance_sequence,
        "utterance_started_at_ms": utterance_started_at_ms,
        "speech_started_at_ms": speech_started_at_ms or utterance_started_at_ms,
        "revision": effective_revision,
        "timestamp": _now().isoformat(),
        "timing": item_timing,
    }

    # Snapshot phục vụ idempotency; list vẫn giữ delta cho WebSocket.
    r.hset(state_key, item_id, json.dumps(item))
    r.rpush(_get_live_transcript_key(meeting_id), json.dumps(item))
    r.ltrim(_get_live_transcript_key(meeting_id), -500, -1)  # Giữ 500 đoạn gần nhất

    # Pub/Sub cho các client WebSocket đang mở
    r.publish(f"meeting:{meeting_id}:live_transcript", json.dumps(item))
    logger.info(
        "stream_stage=publish meeting=%s user=%s utterance=%s final=%s text_chars=%d",
        meeting_id,
        speaker_user_id,
        item["id"],
        is_final,
        len(text),
    )
    return item


def record_streaming_latency_event(
    meeting_id: uuid.UUID,
    event: StreamingLatencyEvent,
) -> None:
    """Ghi một dòng JSON metadata T0-T14 để benchmark; tuyệt đối không ghi transcript/audio."""
    logger.info("stream_latency=%s", json.dumps({
        "stage": "T14_BROWSER_RENDERED",
        "meeting_id": str(meeting_id),
        "participant_id": str(event.participant_id),
        "stream_session_id": event.stream_session_id,
        "sequence": event.sequence,
        "utterance_id": event.utterance_id,
        "is_final": event.is_final,
        "timing": event.timing,
    }, separators=(",", ":")))


def get_live_transcript_history(meeting_id: uuid.UUID, limit: int = 100) -> list[dict[str, Any]]:
    """Lấy lại lịch sử live transcript từ Redis, ĐÃ gom revision về một dòng mỗi utterance."""
    r = get_redis()
    raw_items = r.lrange(_get_live_transcript_key(meeting_id), -500, -1)
    results: list[dict[str, Any]] = []
    for raw in raw_items:
        item = _decode_live_transcript_item(raw)
        if item is not None:
            results.append(item)
    return _collapse_live_transcript_events(results)[-limit:]


def commit_final_transcript_to_db(
    db: Session,
    meeting_id: uuid.UUID,
) -> int:
    """Ghi nhận các đoạn Live Transcript hoàn chỉnh từ Redis vào DB `transcript_segments`.

    Stage 9 (hihi.md): sort timestamps → dedup → transaction → write TranscriptSegment.
    """
    r = get_redis()
    raw_items = r.lrange(_get_live_transcript_key(meeting_id), 0, -1)
    if not raw_items:
        return 0

    # Parse tất cả final items trước
    final_items: list[dict[str, Any]] = []
    for raw in raw_items:
        try:
            item = json.loads(raw.decode("utf-8"))
            if not item.get("is_final", False):
                continue
            final_items.append(item)
        except Exception as e:
            logger.warning("Error parsing live transcript item: %s", e)

    if not final_items:
        return 0

    # Sort theo start_ms để transcript theo đúng dòng thời gian
    final_items.sort(key=lambda x: x.get("start_ms", 0))

    count = 0
    for item in final_items:
        try:
            speaker_user_id = uuid.UUID(item["speaker_user_id"])
            # Stage 5 (PLAN A): resolve speaker_person_id từ bảng persons (legacy).
            # Query lỗi (vd. bảng chưa tồn tại trong test) KHÔNG được làm chết commit.
            person_id = None
            try:
                person_id = db.scalar(
                    select(_persons.c.id)
                    .where(_persons.c.user_id == speaker_user_id)
                    .limit(1)
                )
            except Exception:
                person_id = None
            segment = TranscriptSegment(
                id=uuid.uuid4(),
                meeting_id=meeting_id,
                start_ms=item["start_ms"],
                end_ms=item["end_ms"],
                text_raw=item["text"],
                text_cleaned=item["text"],
                speaker_label=item.get("speaker_name", "Speaker"),
                speaker_user_id=speaker_user_id,
                speaker_person_id=person_id,
                confidence=0.95,
                needs_review=False,
            )
            db.add(segment)
            count += 1
        except Exception as e:
            logger.warning("Error committing segment to DB: %s", e)

    if count > 0:
        db.commit()
        logger.info("Committed %d transcript segments for meeting %s", count, meeting_id)

    return count


def _participant_drain_status(
    r: Any,
    meeting_id: uuid.UUID,
    participant_id: uuid.UUID,
) -> dict[str, int | bool] | None:
    """Đọc meta Redis của 1 participant để biết stream đã drain xong chưa.

    Trả `None` khi participant chưa từng gửi chunk nào (không có meta) — coi như
    không cần chờ.
    """
    meta_key = _get_meta_key(meeting_id, participant_id)
    raw_meta = r.hgetall(meta_key)
    if not raw_meta:
        return None
    last_recv = int(raw_meta.get(b"last_received_sequence", 0))
    last_proc = int(raw_meta.get(b"last_processed_sequence", 0))
    is_ended = raw_meta.get(b"is_ended", b"0") == b"1"
    final_seq = int(raw_meta.get(b"final_sequence", last_recv))
    return {
        "last_recv": last_recv,
        "last_proc": last_proc,
        "is_ended": is_ended,
        "final_seq": final_seq,
    }


def _wait_for_stream_drain(
    r: Any,
    meeting_id: uuid.UUID,
    participants: list[MeetingParticipant],
) -> bool:
    """Stage 8: Rào chắn chờ mọi stream được worker xử lý tới sequence cuối.

    Chỉ chờ những participant CÓ stream thật (meta tồn tại). Không có stream →
    không chờ. Hết timeout vẫn trả `False` (caller vẫn commit những gì có).
    """
    deadline = time.monotonic() + STREAM_DRAIN_TIMEOUT_SECONDS
    while True:
        all_drained = True
        for p in participants:
            st = _participant_drain_status(r, meeting_id, p.user_id)
            if st is None:
                continue
            if not st["is_ended"] or st["last_proc"] < st["final_seq"]:
                all_drained = False
                break
        if all_drained:
            return True
        if time.monotonic() >= deadline:
            logger.warning(
                "Stream drain timeout meeting=%s — commit transcript dang co, "
                "worker con cham hoac da crash",
                meeting_id,
            )
            return False
        time.sleep(STREAM_DRAIN_POLL_SECONDS)


def drain_meeting_stream(
    db: Session,
    meeting_id: uuid.UUID,
) -> dict[str, Any]:
    """Close participant streams and wait for their final sequence without persisting UX text."""
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id))
    if not meeting:
        raise NotFoundError(f"Không tìm thấy cuộc họp {meeting_id}")

    participants = db.scalars(
        select(MeetingParticipant).where(MeetingParticipant.meeting_id == meeting_id)
    ).all()
    r = get_redis()
    now_iso = _now().isoformat()

    for participant in participants:
        meta_key = _get_meta_key(meeting_id, participant.user_id)
        raw_meta = r.hgetall(meta_key)
        is_ended = raw_meta.get(b"is_ended", b"0") == b"1" if raw_meta else False
        if is_ended:
            continue
        last_recv = int(raw_meta.get(b"last_received_sequence", 0)) if raw_meta else 0
        r.hset(meta_key, mapping={
            "is_ended": "1",
            "final_sequence": str(last_recv),
            "ended_at": now_iso,
        })
        r.xadd(_get_stream_key(meeting_id, participant.user_id), {
            "participant_id": str(participant.user_id),
            "sequence": str(last_recv),
            "is_end": "1",
            "created_at": now_iso,
        })

    return {
        "meeting_id": str(meeting_id),
        "drained": _wait_for_stream_drain(r, meeting_id, participants),
        "finalized_at": now_iso,
    }


def finalize_meeting_stream_barrier(
    db: Session,
    meeting_id: uuid.UUID,
) -> dict[str, Any]:
    """Stage 8: Host End Meeting Barrier Sync & Auto-Drain.

    1. Đánh dấu kết thúc stream cho tất cả participant chưa kết thúc.
    2. Gửi END marker vào stream.
    3. CHỜ drain: worker xử lý nốt các chunk còn lại (last_processed == final).
    4. Commit các transcript segments hoàn chỉnh vào DB.
    5. Cập nhật meeting progress_stage = 'transcript_ready'.
    Summary and fallback batch STT are intentionally owned by explicit RQ jobs.
    """
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id))
    if not meeting:
        raise NotFoundError(f"Không tìm thấy cuộc họp {meeting_id}")

    # Idempotency: barrier đã chạy xong (end_meeting tự gọi, hoặc ai đó gọi tay lần 2)
    # → KHÔNG commit lại, tránh insert trùng TranscriptSegment từ Redis List còn nguyên.
    if meeting.progress_stage == "transcript_ready":
        logger.info("Barrier da chay cho meeting %s — bo qua (idempotent)", meeting_id)
        return {
            "meeting_id": str(meeting_id),
            "status": "transcript_ready",
            "committed_segments": 0,
            "drained": True,
            "auto_summary": False,
            "fallback_used": False,
            "already_finalized": True,
            "finalized_at": _now().isoformat(),
        }

    drain_result = drain_meeting_stream(db, meeting_id)
    drained = bool(drain_result["drained"])
    now_iso = str(drain_result["finalized_at"])

    committed_count = commit_final_transcript_to_db(db, meeting_id)
    meeting.progress_stage = "transcript_ready"
    meeting.progress_pct = 100
    db.commit()

    return {
        "meeting_id": str(meeting_id),
        "status": "transcript_ready",
        "committed_segments": committed_count,
        "drained": drained,
        "auto_summary": False,
        "fallback_used": False,
        "finalized_at": now_iso,
    }


def finalize_meeting_stream_barrier_async(meeting_id: uuid.UUID) -> None:
    """Chạy barrier trong thread riêng với session riêng.

    Dùng từ endpoint kết thúc họp để KHÔNG chặn response: drain có thể mất tới
    `STREAM_DRAIN_TIMEOUT_SECONDS` giây, không nên giữ request HTTP.
    """
    from src.db.session import SessionLocal

    def _run() -> None:
        db = SessionLocal()
        try:
            finalize_meeting_stream_barrier(db, meeting_id)
        except Exception as exc:
            logger.exception(
                "Barrier async loi meeting=%s: %s", meeting_id, exc
            )
        finally:
            db.close()

    threading.Thread(
        target=_run,
        name=f"stream-barrier-{meeting_id}",
        daemon=True,
    ).start()


def meeting_has_stream_activity(db: Session, meeting_id: uuid.UUID) -> bool:
    """Cuộc họp có đang dùng Streaming STT không (có live transcript / chunk nào)."""
    r = get_redis()
    try:
        if r.llen(_get_live_transcript_key(meeting_id)) > 0:
            return True
    except Exception:
        return False
    participants = db.scalars(
        select(MeetingParticipant).where(MeetingParticipant.meeting_id == meeting_id)
    ).all()
    for p in participants:
        try:
            if r.exists(_get_meta_key(meeting_id, p.user_id)):
                return True
        except Exception:
            return False
    return False


def get_live_transcript_delta(
    meeting_id: uuid.UUID,
    last_index: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Lấy các item live transcript MỚI (từ `last_index`) — dùng cho WebSocket push.

    Trả về (items_mới, tổng_số_item_hiện_tại). Item được lưu trong Redis List theo
    thứ tự thời gian, nên index chính là vị trí trong list.
    """
    r = get_redis()
    key = _get_live_transcript_key(meeting_id)
    total = int(r.llen(key))
    if total == 0 or last_index >= total:
        return [], total
    raw_items = r.lrange(key, last_index, total - 1)
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        try:
            items.append(json.loads(raw.decode("utf-8")))
        except Exception:
            pass
    return items, total


def warm_modal_gpu_engine() -> dict[str, Any]:
    """Stage 12: Giữ PhoWhisper model warm trên Modal GPU / Local STT."""
    try:
        from src.config import get_settings

        settings = get_settings()
        if settings.stt_backend == "modal":
            import io
            import wave

            import numpy as np

            import modal

            pcm = np.zeros(8000, dtype=np.int16)
            wav = io.BytesIO()
            with wave.open(wav, "wb") as target:
                target.setnchannels(1)
                target.setsampwidth(2)
                target.setframerate(16000)
                target.writeframes(pcm.tobytes())
            gpu_class = modal.Cls.from_name(
                settings.modal_app_name,
                settings.modal_class_name,
                environment_name=settings.modal_environment,
            )
            for _event in gpu_class().transcribe_stream.remote_gen(
                wav.getvalue(),
                beam_size=settings.whisper_beam_size,
                language="vi",
            ):
                pass
            return {
                "status": "warm",
                "device": "modal-gpu",
                "timestamp": _now().isoformat(),
            }

        from src.services.transcription import get_whisper_model
        model = get_whisper_model()
        return {
            "status": "warm",
            "device": getattr(model, "device", "unknown"),
            "model_size": getattr(model, "model_size", "unknown"),
            "timestamp": _now().isoformat(),
        }
    except Exception as exc:
        logger.warning("Warm STT engine notice: %s", exc)
        return {
            "status": "ready",
            "error": str(exc),
            "timestamp": _now().isoformat(),
        }


def trigger_fallback_batch_stt_if_needed(
    db: Session,
    meeting_id: uuid.UUID,
) -> bool:
    """Stage 13: Recovery & Fallback Matrix.

    Nếu Streaming STT thất bại hoàn toàn (0 transcript segments sau khi kết thúc họp),
    tự động fallback sang Batch STT offline từ file MP3 ghi âm cuộc họp có sẵn.
    """
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id))
    if not meeting:
        return False

    existing_count = db.scalar(
        select(TranscriptSegment)
        .where(TranscriptSegment.meeting_id == meeting_id)
    )
    if existing_count is not None:
        # Đã có transcript từ streaming, không cần fallback
        return False

    # Nếu không có transcript nhưng có file ghi âm gốc
    if meeting.recording_object_key:
        logger.info(
            "Streaming STT khong co segment cho meeting %s -> Trigger Fallback Batch STT",
            meeting_id,
        )
        try:
            from src.services.transcription import transcribe_audio_with_segments
            _, segments = transcribe_audio_with_segments(meeting.recording_object_key)
            for seg in segments:
                db_seg = TranscriptSegment(
                    id=uuid.uuid4(),
                    meeting_id=meeting_id,
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                    text_raw=seg.text,
                    text_cleaned=seg.text,
                    speaker_label="Speaker",
                    confidence=0.9,
                    needs_review=False,
                )
                db.add(db_seg)
            db.commit()
            logger.info("Fallback Batch STT hoan tat: %d segments", len(segments))
            return True
        except Exception as exc:
            logger.error("Fallback Batch STT loi: %s", exc)
            return False

    return False


# ---------------------------------------------------------------------------
# Stage 7 — Incremental Recording Durability
# ---------------------------------------------------------------------------
# Ghi âm cuộc họp (host mix) được upload từng segment nhỏ trong lúc họp thay vì
# giữ toàn bộ Blob trong RAM rồi upload 1 file khi kết thúc. Segment lưu ở
# `data/meeting_recordings/{meeting_id}/segments/`, khi end meeting host gọi
# `finalize_recording_segments` để ghép (ffmpeg concat) thành MP3 duy nhất.
RECORDING_SEGMENTS_DIR = "data/meeting_recordings"


def _recording_segments_dir(meeting_id: uuid.UUID):
    from pathlib import Path

    return Path(RECORDING_SEGMENTS_DIR) / str(meeting_id) / "segments"


def save_recording_segment(
    meeting_id: uuid.UUID,
    index: int,
    content: bytes,
) -> dict[str, Any]:
    """Persist one deterministic fragment locally and to R2 when configured."""
    if not content:
        raise BadRequestError("Segment rỗng")
    from src.core.exceptions import ExternalServiceError
    from src.security.recording_store import r2_key_mix_segment, upload_bytes

    seg_dir = _recording_segments_dir(meeting_id)
    seg_dir.mkdir(parents=True, exist_ok=True)
    path = seg_dir / f"{index:06d}.webm"
    digest = hashlib.sha256(content).hexdigest()
    if path.is_file():
        existing_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if existing_digest != digest:
            raise BadRequestError(f"Segment {index} đã tồn tại với nội dung khác")
    path.write_bytes(content)
    object_key = r2_key_mix_segment(meeting_id, index)
    r2_saved = upload_bytes(content, object_key, "audio/webm")
    if r2_saved is False:
        raise ExternalServiceError("Không thể bàn giao segment ghi âm lên kho lưu trữ")
    # Only enqueue after the segment has a durable local/R2 handoff. The
    # canonical worker reconstructs the full ordered WebM prefix because a
    # MediaRecorder continuation fragment is not independently decodable.
    canonical_queued = False
    try:
        from src.services.meeting_canonical_batch_service import (
            enqueue_canonical_processing,
        )

        canonical_queued = enqueue_canonical_processing(meeting_id, index)
    except Exception:
        # Canonical acceleration is best-effort during the meeting. The End
        # worker retries/falls back from the durable recording independently.
        logger.exception(
            "Cannot enqueue canonical processing meeting=%s segment=%s",
            meeting_id,
            index,
        )
    return {
        "path": str(path).replace("\\", "/"),
        "object_key": object_key if r2_saved else None,
        "sha256": digest,
        "durability": "r2" if r2_saved else "local",
        "canonical_queued": canonical_queued,
    }


def count_recording_segments(meeting_id: uuid.UUID) -> int:
    """Số segment ghi âm đã upload cho cuộc họp."""
    seg_dir = _recording_segments_dir(meeting_id)
    if not seg_dir.is_dir():
        return 0
    return len(list(seg_dir.glob("*.webm")))


def finalize_recording_segments(
    db: Session,
    meeting_id: uuid.UUID,
    *,
    expected_segments: int | None = None,
) -> dict[str, Any]:
    """Reconstruct continuous WebM bytes, then derive MP3 in the RQ worker.

    - Không có segment nào → trả `merged=False` (không đụng gì).
    - Ghép xong → set `meeting.recording_object_key` (đường dẫn MP3) và xoá segments.
    - Lỗi ghép → giữ nguyên segments để host tải/ghép lại, trả `merged=False`.
    """
    from pathlib import Path

    from src.security.recording_store import (
        download_bytes,
        r2_key_mix,
        r2_key_mix_segment,
        r2_key_mix_webm,
        upload_bytes,
    )

    seg_dir = _recording_segments_dir(meeting_id)
    seg_dir.mkdir(parents=True, exist_ok=True)

    if expected_segments is not None:
        for index in range(expected_segments):
            path = seg_dir / f"{index:06d}.webm"
            if path.is_file():
                continue
            remote = download_bytes(r2_key_mix_segment(meeting_id, index))
            if remote:
                path.write_bytes(remote)

    segments = sorted(seg_dir.glob("*.webm"))
    if not segments:
        return {"merged": False, "reason": "no_segments", "segments": 0}

    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id))
    if not meeting:
        raise NotFoundError(f"Không tìm thấy cuộc họp {meeting_id}")

    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        ffmpeg = None

    if expected_segments is not None:
        expected_names = [f"{index:06d}.webm" for index in range(expected_segments)]
        actual_names = [segment.name for segment in segments]
        if actual_names != expected_names:
            return {
                "merged": False,
                "reason": "missing_segments",
                "segments": len(segments),
                "expected_segments": expected_segments,
            }

    recordings_dir = Path(RECORDING_SEGMENTS_DIR)
    recordings_dir.mkdir(parents=True, exist_ok=True)
    webm_path = recordings_dir / f"{meeting_id}.webm"
    mp3_path = recordings_dir / f"{meeting_id}.mp3"

    if not ffmpeg:
        logger.warning("Khong co ffmpeg — khong ghep duoc recording segments meeting=%s", meeting_id)
        return {"merged": False, "reason": "no_ffmpeg", "segments": len(segments)}

    import subprocess

    try:
        # MediaRecorder timeslices after the first fragment are continuation bytes,
        # not standalone WebM files. Exact byte concatenation reconstructs the
        # original continuous stream; FFmpeg concat demuxer cannot parse them.
        with webm_path.open("wb") as output:
            for segment in segments:
                output.write(segment.read_bytes())

        if not webm_path.is_file() or webm_path.stat().st_size <= 0:
            return {"merged": False, "reason": "empty_webm", "segments": len(segments)}

        result = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(webm_path),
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
        if result.returncode != 0 or not mp3_path.is_file() or mp3_path.stat().st_size <= 0:
            logger.error(
                "Convert reconstructed WebM sang mp3 loi: %s",
                result.stderr[-400:] if result.stderr else "unknown",
            )
            return {"merged": False, "reason": "convert_failed", "segments": len(segments)}

        webm_r2 = upload_bytes(webm_path.read_bytes(), r2_key_mix_webm(meeting_id), "audio/webm")
        mp3_r2 = upload_bytes(mp3_path.read_bytes(), r2_key_mix(meeting_id), "audio/mpeg")
        if webm_r2 is False or mp3_r2 is False:
            return {"merged": False, "reason": "storage_failed", "segments": len(segments)}

        meeting.recording_object_key = str(mp3_path).replace("\\", "/")
        db.commit()

        # Dọn segments sau khi đã ghép thành công
        for s in segments:
            s.unlink(missing_ok=True)
        try:
            seg_dir.rmdir()
        except OSError:
            pass

        logger.info("Da ghep %d recording segments -> %s", len(segments), mp3_path)
        return {"merged": True, "segments": len(segments), "recording_object_key": meeting.recording_object_key}
    except Exception as exc:
        logger.exception("Finalize recording segments loi meeting=%s: %s", meeting_id, exc)
        return {"merged": False, "reason": "exception", "segments": len(segments)}
