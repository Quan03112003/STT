"""Endpoints API cho Online Meeting Streaming STT — `/api/v1/meetings/{id}/stream`."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any

from fastapi import APIRouter, File, Query, UploadFile, WebSocket, WebSocketDisconnect, status

from src.api.deps import CurrentUser, DbSession
from src.core.security import decode_access_token
from src.db.models import Meeting
from src.models.meeting_stream import (
    AudioChunkIngestResponse,
    AudioChunkPayload,
    EndStreamRequest,
    MeetingStreamStatusResponse,
    StreamingLatencyEvent,
    StreamParticipantStatus,
)
from src.services import meeting_stream_service

router = APIRouter(prefix="/meetings", tags=["Meeting Streaming"])


@router.post(
    "/{meeting_id}/stream/chunk",
    response_model=AudioChunkIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Gửi chunk âm thanh PCM mono 16kHz từ microphone participant",
)
def ingest_chunk(
    meeting_id: uuid.UUID,
    payload: AudioChunkPayload,
    current_user: CurrentUser,
    db: DbSession,
) -> AudioChunkIngestResponse:
    """Tiếp nhận 1 chunk âm thanh PCM thô từ trình duyệt và đẩy vào Redis Stream.

    Thành phần xử lý:
    - Kiểm tra token người dùng hợp lệ
    - Đảm bảo idempotency chống gửi lặp sequence
    - Đẩy dữ liệu vào Redis Stream tương ứng với `participant_id`
    """
    # Gán participant_id theo token đăng nhập nếu client không tự gửi hoặc gửi lệch
    payload.participant_id = current_user.id
    return meeting_stream_service.ingest_audio_chunk(
        db,
        meeting_id,
        payload,
        api_received_at_ms=int(time.time() * 1000),
    )


@router.post(
    "/{meeting_id}/stream/latency-event",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Diagnostic gated: ghi nhận mốc browser render của live transcript",
)
def record_latency_event(
    meeting_id: uuid.UUID,
    event: StreamingLatencyEvent,
    current_user: CurrentUser,
) -> dict[str, str]:
    if os.getenv("STREAMING_LATENCY_DEBUG", "").lower() != "true":
        return {"status": "disabled"}
    event.participant_id = current_user.id
    meeting_stream_service.record_streaming_latency_event(meeting_id, event)
    return {"status": "accepted"}


@router.post(
    "/{meeting_id}/stream/end",
    response_model=StreamParticipantStatus,
    summary="Đánh dấu kết thúc stream audio của participant",
)
def end_stream(
    meeting_id: uuid.UUID,
    request: EndStreamRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> StreamParticipantStatus:
    """Báo tín hiệu kết thúc stream cho 1 participant (gửi marker END vào Redis Stream)."""
    request.participant_id = current_user.id
    return meeting_stream_service.end_participant_stream(db, meeting_id, request)


@router.get(
    "/{meeting_id}/stream/status",
    response_model=MeetingStreamStatusResponse,
    summary="Kiểm tra trạng thái tiến trình stream và rào chắn (Barrier status)",
)
def get_stream_status(
    meeting_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> MeetingStreamStatusResponse:
    """Trả về trạng thái tiến độ stream của từng participant và độ trễ xử lý của worker."""
    return meeting_stream_service.get_stream_status(db, meeting_id)


@router.get(
    "/{meeting_id}/stream/live-transcript",
    response_model=list[dict[str, Any]],
    summary="Lấy lịch sử Live Transcript gần nhất của phòng họp",
)
def get_live_transcript_history(
    meeting_id: uuid.UUID,
    current_user: CurrentUser,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Trả về các câu transcript thời gian thực từ Redis buffer để hiển thị UI."""
    return meeting_stream_service.get_live_transcript_history(meeting_id, limit=limit)


@router.post(
    "/{meeting_id}/stream/flush",
    summary="Flush các chunk còn lại và ghi nhận transcript hoàn chỉnh vào DB",
)
def flush_transcript(
    meeting_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, Any]:
    """Hoàn tất ghi nhận dữ liệu từ Redis Live Transcript vào Postgres `transcript_segments`."""
    committed_count = meeting_stream_service.commit_final_transcript_to_db(db, meeting_id)
    return {
        "status": "completed",
        "meeting_id": str(meeting_id),
        "committed_segments": committed_count,
    }


@router.post(
    "/{meeting_id}/stream/finalize-barrier",
    summary="Stage 8: Tự động đóng barrier, drain queue và commit transcript",
)
def finalize_barrier(
    meeting_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, Any]:
    """Barrier Synchronization khi kết thúc meeting."""
    return meeting_stream_service.finalize_meeting_stream_barrier(db, meeting_id)


@router.post(
    "/stream/warm-gpu",
    summary="Stage 12: Giữ STT engine / Modal GPU warm",
)
def warm_gpu(
    current_user: CurrentUser,
) -> dict[str, Any]:
    """Ping giữ warm PhoWhisper."""
    return meeting_stream_service.warm_modal_gpu_engine()


@router.post(
    "/{meeting_id}/stream/fallback-batch",
    summary="Stage 13: Kích hoạt fallback sang Batch STT offline nếu streaming lỗi",
)
def trigger_fallback_batch(
    meeting_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, Any]:
    """Fallback tự động sang file ghi âm gốc."""
    success = meeting_stream_service.trigger_fallback_batch_stt_if_needed(db, meeting_id)
    return {
        "meeting_id": str(meeting_id),
        "fallback_triggered": success,
    }


@router.websocket("/{meeting_id}/stream/ws")
async def live_transcript_ws(websocket: WebSocket, meeting_id: uuid.UUID) -> None:
    """Stage 6: WebSocket push live transcript — UI nhận câu mới ngay khi worker publish.

    Kênh đọc delta từ Redis List (`get_live_transcript_delta`) và đẩy từng item qua
    WebSocket. Client mới join nhận luôn toàn bộ lịch sử gần nhất (limit 100).
    """
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=1008)
        return
    try:
        payload = decode_access_token(token)
        user_id = str(payload.get("sub") or "")
        if not user_id:
            await websocket.close(code=1008)
            return
    except Exception:
        await websocket.close(code=1008)
        return

    await websocket.accept()

    last_index = 0
    try:
        while True:
            items, total = await asyncio.to_thread(
                meeting_stream_service.get_live_transcript_delta,
                meeting_id,
                last_index,
            )
            for item in items:
                outbound = dict(item)
                if os.getenv("STREAMING_LATENCY_DEBUG", "").lower() == "true":
                    timing = dict(outbound.get("timing") or {})
                    timing["t11_ws_send_ms"] = int(time.time() * 1000)
                    outbound["timing"] = timing
                await websocket.send_json(outbound)
            last_index = total
            await asyncio.sleep(0.4)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass


def _require_host(
    db: DbSession,
    meeting_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Meeting:
    """Host-only guard dùng chung cho các endpoint Stage 7 (recording segments)."""
    from src.core.exceptions import ForbiddenError, NotFoundError

    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise NotFoundError(f"Không tìm thấy cuộc họp {meeting_id}")
    if meeting.host_id != user_id:
        raise ForbiddenError("Chỉ chủ phòng mới được upload / ghép ghi âm")
    return meeting


@router.post(
    "/{meeting_id}/stream/recording-segment",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Stage 7: Upload 1 segment ghi âm (webm) trong lúc họp — chỉ host",
)
async def upload_recording_segment(
    meeting_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    file: UploadFile = File(...),
    index: int = Query(0, ge=0, description="Số thứ tự segment (bắt đầu 0)"),
) -> dict[str, Any]:
    """Lưu segment ghi âm nhỏ (host mix) — thay vì giữ toàn bộ blob trong RAM."""
    _require_host(db, meeting_id, current_user.id)
    content = await file.read()
    receipt = meeting_stream_service.save_recording_segment(meeting_id, index, content)
    return {
        "status": "accepted",
        "meeting_id": str(meeting_id),
        "index": index,
        **receipt,
        "total_segments": meeting_stream_service.count_recording_segments(meeting_id),
    }


@router.post(
    "/{meeting_id}/stream/recording-finalize",
    summary="Stage 7: Ghép các segment ghi âm thành MP3 cuối (host bấm End Meeting)",
)
def finalize_recording(
    meeting_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, Any]:
    """Ghép (ffmpeg concat) toàn bộ segment webm → MP3, set `recording_object_key`."""
    _require_host(db, meeting_id, current_user.id)
    result = meeting_stream_service.finalize_recording_segments(db, meeting_id)
    return {
        "meeting_id": str(meeting_id),
        **result,
    }
