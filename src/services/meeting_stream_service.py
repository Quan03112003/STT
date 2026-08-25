"""Business logic xử lý Redis Streams & Ingestion cho Online Meeting Streaming STT."""

from __future__ import annotations

import json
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


def ingest_audio_chunk(
    db: Session,
    meeting_id: uuid.UUID,
    payload: AudioChunkPayload,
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
    last_seq = int(raw_meta.get(b"last_received_sequence", -1)) if raw_meta else -1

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
    chunk_data = {
        "stream_session_id": payload.stream_session_id,
        "participant_id": str(payload.participant_id),
        "sequence": str(payload.sequence),
        "start_ms": str(payload.start_ms),
        "end_ms": str(payload.end_ms),
        "pcm_base64": payload.pcm_base64,
        "is_end": "0",
        "created_at": _now().isoformat(),
    }
    r.xadd(stream_key, chunk_data)

    # Cập nhật metadata sequence
    r.hset(meta_key, mapping={
        "stream_session_id": payload.stream_session_id,
        "last_received_sequence": str(payload.sequence),
        "updated_at": _now().isoformat(),
    })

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

    r.hset(meta_key, mapping={
        "is_ended": "1",
        "final_sequence": str(request.final_sequence),
        "ended_at": _now().isoformat(),
    })

    # Ghi marker END vào stream
    r.xadd(stream_key, {
        "participant_id": str(request.participant_id),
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
) -> dict[str, Any]:
    """Đẩy live transcript fragment vào Redis List và Pub/Sub channel để UI realtime nhận được."""
    r = get_redis()
    item = {
        "id": str(uuid.uuid4()),
        "meeting_id": str(meeting_id),
        "speaker_user_id": str(speaker_user_id),
        "speaker_name": speaker_name,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "text": text,
        "is_final": is_final,
        "timestamp": _now().isoformat(),
    }

    # Lưu vào Redis List để hỗ trợ client mới join lấy lại lịch sử
    r.rpush(_get_live_transcript_key(meeting_id), json.dumps(item))
    r.ltrim(_get_live_transcript_key(meeting_id), -500, -1)  # Giữ 500 đoạn gần nhất

    # Pub/Sub cho các client WebSocket đang mở
    r.publish(f"meeting:{meeting_id}:live_transcript", json.dumps(item))
    return item


def get_live_transcript_history(meeting_id: uuid.UUID, limit: int = 100) -> list[dict[str, Any]]:
    """Lấy lại lịch sử live transcript từ Redis."""
    r = get_redis()
    raw_items = r.lrange(_get_live_transcript_key(meeting_id), -limit, -1)
    results = []
    for raw in raw_items:
        try:
            results.append(json.loads(raw.decode("utf-8")))
        except Exception:
            pass
    return results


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


def _auto_trigger_summary(
    db: Session,
    meeting: Meeting,
    meeting_id: uuid.UUID,
) -> bool:
    """Stage 10: Tự động kích hoạt Multi-Agent Summary khi transcript đã sẵn sàng."""
    try:
        from src.services.meeting_summary_service import start_meeting_summary

        host = db.get(User, meeting.host_id)
        if host is None:
            logger.warning("Khong tim thay host %s de auto summary", meeting.host_id)
            return False
        start_meeting_summary(db, host, meeting_id)
        logger.info("Auto-trigger multi-agent summary cho meeting %s", meeting_id)
        return True
    except Exception as exc:
        logger.warning("Auto-trigger summary loi (khong ngung barrier): %s", exc)
        return False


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
    6. Stage 10: nếu có transcript → tự động chạy Multi-Agent summary.
       Stage 13: nếu KHÔNG có transcript nhưng có file ghi âm → fallback Batch STT,
       rồi cũng tự động chạy summary.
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

    participants = db.scalars(
        select(MeetingParticipant).where(MeetingParticipant.meeting_id == meeting_id)
    ).all()

    r = get_redis()
    now_iso = _now().isoformat()

    # Flush all participants streams
    for p in participants:
        meta_key = _get_meta_key(meeting_id, p.user_id)
        raw_meta = r.hgetall(meta_key)
        is_ended = raw_meta.get(b"is_ended", b"0") == b"1" if raw_meta else False

        if not is_ended:
            last_recv = int(raw_meta.get(b"last_received_sequence", 0)) if raw_meta else 0
            stream_key = _get_stream_key(meeting_id, p.user_id)
            r.hset(meta_key, mapping={
                "is_ended": "1",
                "final_sequence": str(last_recv),
                "ended_at": now_iso,
            })
            r.xadd(stream_key, {
                "participant_id": str(p.user_id),
                "sequence": str(last_recv),
                "is_end": "1",
                "created_at": now_iso,
            })

    # Rào chắn: chờ worker drain xong (có timeout) trước khi commit
    drained = _wait_for_stream_drain(r, meeting_id, participants)

    committed_count = commit_final_transcript_to_db(db, meeting_id)
    meeting.progress_stage = "transcript_ready"
    meeting.progress_pct = 100
    db.commit()

    # Stage 10 + Stage 13: tự động summary / fallback batch STT
    auto_summary = False
    fallback_used = False
    if committed_count > 0:
        auto_summary = _auto_trigger_summary(db, meeting, meeting_id)
    else:
        logger.info(
            "Streaming STT khong co segment cho meeting %s — kiem tra fallback batch",
            meeting_id,
        )
        fallback_used = trigger_fallback_batch_stt_if_needed(db, meeting_id)
        if fallback_used:
            auto_summary = _auto_trigger_summary(db, meeting, meeting_id)

    return {
        "meeting_id": str(meeting_id),
        "status": "transcript_ready",
        "committed_segments": committed_count,
        "drained": drained,
        "auto_summary": auto_summary,
        "fallback_used": fallback_used,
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
) -> str:
    """Lưu 1 segment ghi âm (webm/opus) của cuộc họp — Stage 7."""
    if not content:
        raise BadRequestError("Segment rỗng")
    seg_dir = _recording_segments_dir(meeting_id)
    seg_dir.mkdir(parents=True, exist_ok=True)
    path = seg_dir / f"{index:06d}.webm"
    path.write_bytes(content)
    return str(path).replace("\\", "/")


def count_recording_segments(meeting_id: uuid.UUID) -> int:
    """Số segment ghi âm đã upload cho cuộc họp."""
    seg_dir = _recording_segments_dir(meeting_id)
    if not seg_dir.is_dir():
        return 0
    return len(list(seg_dir.glob("*.webm")))


def finalize_recording_segments(
    db: Session,
    meeting_id: uuid.UUID,
) -> dict[str, Any]:
    """Stage 7: Ghép các segment ghi âm (ffmpeg concat) thành MP3 cuối cùng.

    - Không có segment nào → trả `merged=False` (không đụng gì).
    - Ghép xong → set `meeting.recording_object_key` (đường dẫn MP3) và xoá segments.
    - Lỗi ghép → giữ nguyên segments để host tải/ghép lại, trả `merged=False`.
    """
    from pathlib import Path

    seg_dir = _recording_segments_dir(meeting_id)
    if not seg_dir.is_dir():
        return {"merged": False, "reason": "no_segments", "segments": 0}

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

    recordings_dir = Path(RECORDING_SEGMENTS_DIR)
    recordings_dir.mkdir(parents=True, exist_ok=True)
    mp3_path = recordings_dir / f"{meeting_id}.mp3"

    if not ffmpeg:
        logger.warning("Khong co ffmpeg — khong ghep duoc recording segments meeting=%s", meeting_id)
        return {"merged": False, "reason": "no_ffmpeg", "segments": len(segments)}

    import subprocess

    # File list cho concat demuxer: mỗi dòng `file 'path'` theo đúng thứ tự index.
    # BẮT BUỘC dùng đường dẫn TUYỆT ĐỐI: ffmpeg (đặc biệt trên Windows) resolve
    # đường dẫn tương đối theo thư mục chứa concat.txt → lỗi "No such file".
    list_path = (seg_dir / "concat.txt").resolve()
    lines = [f"file '{s.resolve().as_posix()}'" for s in segments]
    list_path.write_text("\n".join(lines), encoding="utf-8")

    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_path),
                "-c",
                "copy",
                "-fflags",
                "+genpts",
                str(mp3_path),
            ],
            capture_output=True,
            check=False,
        )
        # concat copy thẳng ra .mp3 chỉ đúng khi codec đã là mp3; segment là webm/opus
        # nên phải convert qua bước 2 — nếu bước 1 thành công thì encode lại cho chắc.
        if result.returncode == 0 and mp3_path.is_file() and mp3_path.stat().st_size > 0:
            tmp = recordings_dir / f"{meeting_id}_concat.webm"
            mp3_path.rename(tmp)
            result2 = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(tmp),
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
            tmp.unlink(missing_ok=True)
            if result2.returncode != 0 or not mp3_path.is_file():
                logger.error(
                    "Convert recording concat sang mp3 loi: %s",
                    result2.stderr[-400:] if result2.stderr else "unknown",
                )
                return {"merged": False, "reason": "convert_failed", "segments": len(segments)}
        else:
            logger.error(
                "Concat recording segments loi: %s",
                result.stderr[-400:] if result.stderr else "unknown",
            )
            return {"merged": False, "reason": "concat_failed", "segments": len(segments)}

        meeting.recording_object_key = str(mp3_path).replace("\\", "/")
        db.commit()

        # Dọn segments sau khi đã ghép thành công
        for s in segments:
            s.unlink(missing_ok=True)
        list_path.unlink(missing_ok=True)
        try:
            seg_dir.rmdir()
        except OSError:
            pass

        logger.info("Da ghep %d recording segments -> %s", len(segments), mp3_path)
        return {"merged": True, "segments": len(segments), "recording_object_key": meeting.recording_object_key}
    except Exception as exc:
        logger.exception("Finalize recording segments loi meeting=%s: %s", meeting_id, exc)
        return {"merged": False, "reason": "exception", "segments": len(segments)}


