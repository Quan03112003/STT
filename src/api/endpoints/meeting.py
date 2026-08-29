"""Endpoints domain meeting → `/api/v1/meetings`."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from fastapi import APIRouter, File, Query, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse
from redis.exceptions import RedisError
from rq import Retry
from rq.exceptions import InvalidJobOperation
from rq.job import Job

from src.api.deps import CurrentUser, DbSession
from src.config import get_settings
from src.core.exceptions import ExternalServiceError, ForbiddenError
from src.core.security import decode_access_token
from src.db.enums import MeetingStatus
from src.db.session import SessionLocal
from src.models.common import ErrorResponse
from src.models.meeting import (
    CreateMeetingRequest,
    CreateOfflineMeetingRequest,
    IngestMeetingTranscriptRequest,
    JoinMeetingRequest,
    LiveKitTokenResponse,
    MeetingInviteResponse,
    MeetingMessageResponse,
    MeetingResponse,
    MeetingSpeakerRecordingItem,
    MeetingSummaryResponse,
    MeetingTranscriptResponse,
    OfflineLiveTranscriptResponse,
    SendMeetingInviteRequest,
    SendMeetingMessageRequest,
    UpdateMeetingMediaRequest,
)
from src.models.operation import OperationSourceType, OperationStateResponse, OperationStatus, OperationType
from src.queue import get_queue
from src.services import (
    livekit_service,
    meeting_service,
    meeting_speaker_service,
    meeting_transcript_service,
    offline_meeting_stream_service,
    operation_service,
    user_operation_service,
)
from src.services.meeting_finalization_service import finalize_meeting_job
from src.services.meeting_live_transcription_service import (
    persist_live_pcm_window,
    transcribe_pcm_audio_window,
    validate_live_transcription_upload,
)
from src.services.stt_modal import prewarm_stt_modal

router = APIRouter(prefix="/meetings", tags=["Meetings"])


class MeetingSignalManager:
    """WebRTC signaling mesh theo từng phòng họp."""

    def __init__(self) -> None:
        # meeting_id -> user_id -> websocket
        self._rooms: dict[str, dict[str, WebSocket]] = {}

    async def connect(self, meeting_id: str, user_id: str, websocket: WebSocket) -> list[str]:
        await websocket.accept()
        room = self._rooms.setdefault(meeting_id, {})
        old = room.get(user_id)
        # Gắn socket mới TRƯỚC khi đóng socket cũ → finally cũ không tưởng nhầm user đã thoát
        room[user_id] = websocket
        peers = [peer_id for peer_id in room if peer_id != user_id]
        if old is not None and old is not websocket:
            try:
                await old.close()
            except Exception:
                pass
        return peers

    def disconnect(self, meeting_id: str, user_id: str, websocket: WebSocket) -> None:
        room = self._rooms.get(meeting_id)
        if not room:
            return
        if room.get(user_id) is websocket:
            room.pop(user_id, None)
        if not room:
            self._rooms.pop(meeting_id, None)

    def has_user(self, meeting_id: str, user_id: str) -> bool:
        room = self._rooms.get(meeting_id) or {}
        return user_id in room

    async def send_to(self, meeting_id: str, user_id: str, payload: dict[str, Any]) -> None:
        room = self._rooms.get(meeting_id) or {}
        socket = room.get(user_id)
        if socket is None:
            return
        try:
            await socket.send_json(payload)
        except Exception:
            pass

    async def broadcast(self, meeting_id: str, payload: dict[str, Any], *, exclude: str | None = None) -> None:
        room = self._rooms.get(meeting_id) or {}
        for peer_id, socket in list(room.items()):
            if exclude and peer_id == exclude:
                continue
            try:
                await socket.send_json(payload)
            except Exception:
                pass


signal_manager = MeetingSignalManager()


@router.get(
    "",
    response_model=list[MeetingSummaryResponse],
    summary="Lịch sử phòng họp / tìm kiếm ghi âm",
)
def list_meetings(
    db: DbSession,
    user: CurrentUser,
    q: str | None = Query(default=None, description="Tìm theo tiêu đề hoặc mã phòng"),
    recordings_only: bool = Query(default=False, description="Chỉ trả cuộc họp có file ghi âm"),
) -> list[MeetingSummaryResponse]:
    return meeting_service.list_my_meetings(db, user, q=q, recordings_only=recordings_only)


@router.post(
    "",
    response_model=MeetingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo phòng họp mới",
    responses={401: {"model": ErrorResponse}},
)
def create_meeting(payload: CreateMeetingRequest, db: DbSession, user: CurrentUser) -> MeetingResponse:
    return meeting_service.create_meeting(db, user, payload.title, payload.password)


@router.post("/offline", response_model=MeetingResponse, status_code=status.HTTP_201_CREATED)
def create_offline_meeting(
    payload: CreateOfflineMeetingRequest, db: DbSession, user: CurrentUser
) -> MeetingResponse:
    """Plan B: một laptop/microphone chung, không tạo phòng LiveKit."""
    return offline_meeting_stream_service.create_offline_meeting(db, user, payload.title)


@router.post("/offline/prewarm")
def prewarm_offline_stt(user: CurrentUser) -> dict[str, str]:
    """Start PhoWhisper before recording to reduce first-window cold start."""
    _ = user
    return {"call_id": prewarm_stt_modal()}


@router.post("/{meeting_id}/offline/recording-chunk", status_code=status.HTTP_204_NO_CONTENT)
async def upload_offline_recording_chunk(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    sequence: int = Query(..., ge=0),
    audio: UploadFile = File(..., description="MediaRecorder archive chunk"),
) -> None:
    """Durable branch: ACK chỉ sau khi chunk archive đã ghi xuống disk."""
    offline_meeting_stream_service.ingest_recording_chunk(
        db, user, meeting_id, sequence=sequence, payload=await audio.read()
    )


@router.post("/{meeting_id}/offline/pcm", status_code=status.HTTP_202_ACCEPTED)
async def upload_offline_pcm_chunk(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    sequence: int = Query(..., ge=0),
    start_ms: int = Query(..., ge=0),
    end_ms: int = Query(..., ge=0),
    sample_rate: int = Query(..., ge=8000, le=48000),
    audio: UploadFile = File(..., description="float32 mono PCM"),
) -> dict[str, str]:
    """AI branch: transport chunk vào Redis Stream, consumer STT/DIA xử lý sau."""
    stream_id = offline_meeting_stream_service.ingest_pcm_chunk(
        db,
        user,
        meeting_id,
        sequence=sequence,
        start_ms=start_ms,
        end_ms=end_ms,
        sample_rate=sample_rate,
        pcm=await audio.read(),
    )
    return {"stream_id": stream_id}


@router.post("/{meeting_id}/offline/end", response_model=MeetingResponse)
def end_offline_meeting(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    final_sequence: int = Query(..., ge=-1),
) -> MeetingResponse:
    return offline_meeting_stream_service.request_end(
        db, user, meeting_id, final_sequence=final_sequence
    )


@router.get("/{meeting_id}/offline/live-transcript", response_model=OfflineLiveTranscriptResponse)
def get_offline_live_transcript(
    meeting_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> OfflineLiveTranscriptResponse:
    return offline_meeting_stream_service.get_live_transcript(db, user, meeting_id)


@router.post(
    "/join",
    response_model=MeetingResponse,
    summary="Tham gia phòng bằng mã + mật khẩu (user đã đăng nhập)",
)
def join_meeting(payload: JoinMeetingRequest, db: DbSession, user: CurrentUser) -> MeetingResponse:
    return meeting_service.join_meeting(db, user, payload.room_name, payload.password)


@router.post(
    "/{meeting_id}/invite",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Gửi lời mời trong ứng dụng theo email tài khoản",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def send_invitation(
    meeting_id: uuid.UUID,
    payload: SendMeetingInviteRequest,
    db: DbSession,
    user: CurrentUser,
) -> None:
    meeting_service.create_meeting_invitation(db, user, meeting_id, str(payload.email))


@router.get("/invites", response_model=list[MeetingInviteResponse], summary="Lời mời họp của tôi")
def list_my_invitations(db: DbSession, user: CurrentUser) -> list[MeetingInviteResponse]:
    return meeting_service.list_my_meeting_invitations(db, user)


@router.post("/invites/{invite_id}/accept", response_model=MeetingResponse, summary="Chấp nhận lời mời họp")
def accept_invitation(invite_id: uuid.UUID, db: DbSession, user: CurrentUser) -> MeetingResponse:
    return meeting_service.accept_meeting_invitation(db, user, invite_id)


@router.post(
    "/invites/{invite_id}/decline",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Từ chối lời mời họp",
)
def decline_invitation(invite_id: uuid.UUID, db: DbSession, user: CurrentUser) -> None:
    meeting_service.decline_meeting_invitation(db, user, invite_id)


@router.get(
    "/{meeting_id}",
    response_model=MeetingResponse,
    summary="Chi tiết phòng (thành viên + chat)",
)
def get_meeting(meeting_id: uuid.UUID, db: DbSession, user: CurrentUser) -> MeetingResponse:
    return meeting_service.get_meeting(db, user, meeting_id)


@router.post(
    "/{meeting_id}/messages",
    response_model=MeetingMessageResponse,
    summary="Gửi tin nhắn trong phòng họp",
)
def send_message(
    meeting_id: uuid.UUID,
    payload: SendMeetingMessageRequest,
    db: DbSession,
    user: CurrentUser,
) -> MeetingMessageResponse:
    return meeting_service.send_message(db, user, meeting_id, payload.content)


@router.patch(
    "/{meeting_id}/media",
    response_model=MeetingResponse,
    summary="Cập nhật trạng thái mic/camera của mình",
)
async def update_media(
    meeting_id: uuid.UUID,
    payload: UpdateMeetingMediaRequest,
    db: DbSession,
    user: CurrentUser,
) -> MeetingResponse:
    result = meeting_service.update_media(db, user, meeting_id, payload.is_muted, payload.is_camera_off)
    # Đồng bộ mic/cam realtime cho mọi người trong phòng (không chờ poll)
    me = next((p for p in result.participants if p.user_id == user.id), None)
    if me is not None:
        await signal_manager.broadcast(
            str(meeting_id),
            {
                "type": "media-state",
                "userId": str(user.id),
                "isMuted": me.is_muted,
                "isCameraOff": me.is_camera_off,
            },
        )
    return result


@router.post(
    "/{meeting_id}/leave",
    response_model=MeetingResponse,
    summary="Rời phòng (thành viên) — cuộc họp vẫn tiếp tục",
)
def leave_meeting(meeting_id: uuid.UUID, db: DbSession, user: CurrentUser) -> MeetingResponse:
    return meeting_service.leave_meeting(db, user, meeting_id)


@router.post(
    "/{meeting_id}/end",
    response_model=MeetingResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Kết thúc họp, bàn giao bền vững và xếp hàng hoàn tất nền",
)
async def end_meeting(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    recording: UploadFile | None = File(default=None),
    final_segment_count: int | None = Query(default=None, ge=0),
) -> MeetingResponse:
    existing = meeting_service._load_meeting(db, meeting_id)
    if existing.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng mới được kết thúc cuộc họp")

    # Legacy fallback: old clients may still send one WebM at End. Persist it as a
    # single fragment; FFmpeg/STT remain in RQ and never run in this HTTP request.
    if recording is not None and recording.filename:
        from src.services import meeting_stream_service
        raw = await recording.read()
        if raw:
            meeting_stream_service.save_recording_segment(meeting_id, 0, raw)
            final_segment_count = 1

    meeting_service.end_meeting(db, user, meeting_id, None, None)
    meeting = meeting_service._load_meeting(db, meeting_id)

    # Repeated End calls return the same accepted lifecycle rather than enqueueing
    # duplicate FFmpeg/STT work.
    if not meeting.rq_job_id or meeting.progress_stage == "failed_finalization":
        job_id = (
            f"meeting-finalize-{meeting_id}"
            if not meeting.rq_job_id
            else f"meeting-finalize-{meeting_id}-{uuid.uuid4().hex[:8]}"
        )
        try:
            rq_job = get_queue().enqueue(
                finalize_meeting_job,
                meeting_id,
                final_segment_count,
                job_id=job_id,
                retry=Retry(max=get_settings().rq_max_retry, interval=[30, 120]),
            )
        except InvalidJobOperation:
            # The enqueue may have succeeded just before a web-process/DB failure.
            # Reattach to the deterministic RQ job instead of duplicating work.
            rq_job = Job.fetch(job_id, connection=get_queue().connection)
        except RedisError as exc:
            meeting.progress_stage = "failed_queue"
            meeting.progress_pct = None
            db.commit()
            raise ExternalServiceError("Hàng đợi hoàn tất cuộc họp chưa sẵn sàng. Vui lòng thử lại.") from exc

        meeting.rq_job_id = rq_job.id
        meeting.progress_stage = "queued"
        meeting.progress_pct = 0
        db.commit()

    await signal_manager.broadcast(str(meeting_id), {"type": "meeting-ended"})
    return meeting_service.get_meeting(db, user, meeting_id)


@router.get(
    "/{meeting_id}/livekit-token",
    response_model=LiveKitTokenResponse,
    summary="Cấp LiveKit AccessToken để join phòng SFU",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
def get_livekit_token(meeting_id: uuid.UUID, db: DbSession, user: CurrentUser) -> LiveKitTokenResponse:
    return livekit_service.create_meeting_token(db, user, meeting_id)


@router.get(
    "/{meeting_id}/transcript",
    response_model=MeetingTranscriptResponse,
    summary="Lấy transcript JSON (blocks → segments) từ DB",
)
def get_transcript(meeting_id: uuid.UUID, db: DbSession, user: CurrentUser) -> MeetingTranscriptResponse:
    return meeting_transcript_service.get_meeting_transcript(db, user, meeting_id)


@router.put(
    "/{meeting_id}/transcript",
    response_model=MeetingTranscriptResponse,
    summary="Ghi đè transcript segments (STT worker / demo ingest)",
)
def put_transcript(
    meeting_id: uuid.UUID,
    payload: IngestMeetingTranscriptRequest,
    db: DbSession,
    user: CurrentUser,
) -> MeetingTranscriptResponse:
    return meeting_transcript_service.replace_meeting_transcript(db, user, meeting_id, payload)


@router.post(
    "/{meeting_id}/transcript/audio",
    response_model=MeetingTranscriptResponse,
    summary="Upload audio mic 1 người → STT → transcript_segments (speaker = user hiện tại)",
)
async def upload_speaker_transcript_audio(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    audio: UploadFile = File(..., description="Audio mic riêng (webm/mp3/wav)"),
    offset_ms: int = Query(default=0, ge=0, description="Offset so với started_at cuộc họp (ms)"),
) -> MeetingTranscriptResponse:
    raw = await audio.read()
    return meeting_transcript_service.ingest_speaker_audio(
        db,
        user,
        meeting_id,
        raw,
        filename=audio.filename,
        offset_ms=offset_ms,
    )


@router.post(
    "/{meeting_id}/transcript/live-pcm",
    response_model=MeetingTranscriptResponse,
    summary="Gửi một cửa sổ PCM để PhoWhisper Modal nhận dạng trực tiếp",
)
async def upload_live_pcm(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    audio: UploadFile = File(..., description="float32 mono PCM"),
    sequence: int = Query(..., ge=0),
    start_ms: int = Query(..., ge=0),
    sample_rate: int = Query(..., ge=8000, le=96000),
) -> MeetingTranscriptResponse:
    raw = await audio.read()
    # Modal blocking client phải chạy ngoài async event loop. DB session chỉ dùng ở request thread.
    validate_live_transcription_upload(db, user, meeting_id)
    segments = await asyncio.to_thread(
        transcribe_pcm_audio_window,
        sample_rate=sample_rate,
        pcm_bytes=raw,
    )
    persist_live_pcm_window(
        db,
        user,
        meeting_id,
        sequence=sequence,
        start_ms=start_ms,
        segments=segments,
    )
    return meeting_transcript_service.get_meeting_transcript(db, user, meeting_id)


@router.post(
    "/{meeting_id}/transcript/retranscribe",
    response_model=MeetingTranscriptResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Chạy lại STT cho từng người nói (giữ nguyên danh tính) — chỉ host",
)
def retranscribe_meeting(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> MeetingTranscriptResponse:
    meeting = meeting_service._load_meeting(db, meeting_id)
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng được nhận dạng lại cuộc họp")
    current = operation_service.get_current_operation(
        OperationSourceType.MEETING, meeting_id, OperationType.RETRANSCRIBE
    )
    if current and current.status in {
        OperationStatus.QUEUED,
        OperationStatus.RUNNING,
        OperationStatus.CANCEL_REQUESTED,
    }:
        return meeting_transcript_service.get_meeting_transcript(db, user, meeting_id)

    operation = operation_service.create_operation(
        operation_type=OperationType.RETRANSCRIBE,
        source_type=OperationSourceType.MEETING,
        source_id=meeting_id,
        user_id=user.id,
        progress_stage="đang chờ nhận dạng lại",
    )
    try:
        rq_job = get_queue().enqueue(
            meeting_transcript_service.run_retranscribe_meeting_job,
            user.id,
            meeting_id,
            operation.run_id,
            job_id=f"ai-operation-{operation.run_id}",
            retry=Retry(max=get_settings().rq_max_retry, interval=[30, 120]),
        )
    except RedisError as exc:
        operation_service.mark_failed(operation.run_id)
        raise ExternalServiceError("Hàng đợi nhận dạng chưa sẵn sàng") from exc
    operation_service.attach_rq_job(operation.run_id, rq_job.id)
    meeting.rq_job_id = rq_job.id
    meeting.progress_stage = "retranscribing"
    meeting.progress_pct = 0
    db.commit()
    return meeting_transcript_service.get_meeting_transcript(db, user, meeting_id)


@router.post(
    "/{meeting_id}/operations/{run_id}/cancel",
    response_model=OperationStateResponse,
    summary="Huỷ đúng một lượt nhận dạng/tóm tắt của cuộc họp",
)
def cancel_meeting_operation(
    meeting_id: uuid.UUID,
    run_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> OperationStateResponse:
    return user_operation_service.cancel_user_operation(
        db,
        user.id,
        OperationSourceType.MEETING,
        meeting_id,
        run_id,
    )


@router.post(
    "/{meeting_id}/recording-anchor",
    summary="Chốt offset ghi âm theo đồng hồ server",
)
def create_recording_anchor(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, int]:
    anchor_ms = meeting_speaker_service.create_recording_anchor(db, user, meeting_id)
    return {"anchor_ms": anchor_ms}


@router.post(
    "/{meeting_id}/speakers/audio",
    response_model=MeetingSpeakerRecordingItem,
    summary="Upload mic của mình → lưu 1 file MP3 theo user",
)
async def upload_speaker_audio(
    meeting_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    audio: UploadFile = File(..., description="Audio mic riêng (webm/mp3)"),
    offset_ms: int | None = Query(
        default=None,
        ge=0,
        deprecated=True,
        description="Fallback cho client cũ; server ưu tiên recording anchor đã lưu",
    ),
) -> MeetingSpeakerRecordingItem:
    raw = await audio.read()
    return meeting_speaker_service.save_speaker_mp3(
        db, user, meeting_id, raw, filename=audio.filename, offset_ms=offset_ms
    )


@router.get(
    "/{meeting_id}/speakers",
    response_model=list[MeetingSpeakerRecordingItem],
    summary="Danh sách file MP3 từng người trong cuộc họp",
)
def list_speaker_recordings(
    meeting_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> list[MeetingSpeakerRecordingItem]:
    return meeting_speaker_service.list_speaker_recordings(db, user, meeting_id)


@router.get(
    "/{meeting_id}/speakers/{speaker_user_id}/audio",
    summary="Tải MP3 mic của một người",
    responses={404: {"model": ErrorResponse}},
)
def download_speaker_audio(
    meeting_id: uuid.UUID,
    speaker_user_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> FileResponse:
    path = meeting_speaker_service.get_speaker_recording_path(db, user, meeting_id, speaker_user_id)
    return FileResponse(
        path,
        media_type="audio/mpeg",
        filename=f"{speaker_user_id}.mp3",
    )


@router.get(
    "/{meeting_id}/recording",
    summary="Tải file ghi âm cuộc họp (MP3)",
    responses={404: {"model": ErrorResponse}},
)
def download_recording(meeting_id: uuid.UUID, db: DbSession, user: CurrentUser) -> FileResponse:
    path = meeting_service.get_recording_path(db, user, meeting_id)
    return FileResponse(
        path,
        media_type=meeting_service.recording_media_type(path),
        filename=path.name,
    )


@router.delete(
    "/{meeting_id}/recording",
    response_model=MeetingSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Xóa file ghi âm cuộc họp",
    responses={404: {"model": ErrorResponse}},
)
def delete_recording(meeting_id: uuid.UUID, db: DbSession, user: CurrentUser) -> MeetingSummaryResponse:
    return meeting_service.delete_recording(db, user, meeting_id)


@router.websocket("/{meeting_id}/ws")
async def meeting_ws(websocket: WebSocket, meeting_id: uuid.UUID) -> None:
    """Kênh signaling WebRTC: offer/answer/ice giữa các user trong phòng."""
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

    room_key = str(meeting_id)
    with SessionLocal() as db:
        from src.db.models import User

        user = db.get(User, uuid.UUID(user_id))
        if user is None:
            await websocket.close(code=1008)
            return
        try:
            meeting_service.get_meeting(db, user, meeting_id)
        except Exception:
            await websocket.close(code=1008)
            return
        full_name = user.full_name

    peers = await signal_manager.connect(room_key, user_id, websocket)
    await websocket.send_json({"type": "peers", "peers": peers})
    await signal_manager.broadcast(
        room_key,
        {"type": "peer-joined", "userId": user_id, "fullName": full_name},
        exclude=user_id,
    )

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                continue

            msg_type = message.get("type")
            if msg_type == "signal":
                target = str(message.get("to") or "")
                if not target:
                    continue
                await signal_manager.send_to(
                    room_key,
                    target,
                    {
                        "type": "signal",
                        "from": user_id,
                        "data": message.get("data"),
                    },
                )
            elif msg_type == "leave":
                break
    except WebSocketDisconnect:
        pass
    finally:
        # Mất mạng / đóng tab / thoát WS thật (không còn socket khác)
        # Reconnect: socket mới gắn trước khi đóng cũ → has_user vẫn true → bỏ qua
        signal_manager.disconnect(room_key, user_id, websocket)
        if signal_manager.has_user(room_key, user_id):
            return

        ended_for_all = False
        with SessionLocal() as db:
            from src.db.models import User

            user = db.get(User, uuid.UUID(user_id))
            if user is not None:
                try:
                    meeting = meeting_service._load_meeting(db, meeting_id)
                    # Host mất kết nối → kết thúc cả phòng (tránh member kẹt phòng trống)
                    if meeting.host_id == user.id and meeting.status == MeetingStatus.LIVE:
                        meeting_service.end_meeting(db, user, meeting_id, None)
                        ended_for_all = True
                    else:
                        meeting_service.leave_meeting(db, user, meeting_id)
                except Exception:
                    try:
                        meeting_service.leave_meeting(db, user, meeting_id)
                    except Exception:
                        pass

        if ended_for_all:
            await signal_manager.broadcast(room_key, {"type": "meeting-ended"})
        else:
            await signal_manager.broadcast(
                room_key,
                {"type": "peer-left", "userId": user_id, "fullName": full_name},
            )
