"""Endpoints của domain "chat" → tất cả nằm dưới `/api/v1/chat`."""

import uuid
from typing import Any

from fastapi import (
    APIRouter,
    File,
    Form,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)

from src.api.deps import CurrentUser, DbSession
from src.core.exceptions import BadRequestError
from src.core.security import decode_access_token
from src.models.chat import (
    AddConversationMemberRequest,
    ChatRequest,
    ChatResponse,
    ConversationMembersResponse,
    ConversationSummaryResponse,
    CreateConversationRequest,
    MessageResponse,
    SendMessageRequest,
    VoiceInsightRequest,
    VoiceMessageInsightResponse,
)
from src.models.common import ErrorResponse
from src.services import chat_service

router = APIRouter(
    prefix="/chat",
    tags=["Chat"],
)

MAX_VOICE_FILE_SIZE = 15 * 1024 * 1024


class ChatConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[
            str,
            set[WebSocket],
        ] = {}

    async def connect(
        self,
        conversation_id: str,
        websocket: WebSocket,
    ) -> None:
        await websocket.accept()

        self._connections.setdefault(
            conversation_id,
            set(),
        ).add(websocket)

    def disconnect(
        self,
        conversation_id: str,
        websocket: WebSocket,
    ) -> None:
        sockets = self._connections.get(conversation_id)

        if sockets is None:
            return

        sockets.discard(websocket)

        if not sockets:
            self._connections.pop(
                conversation_id,
                None,
            )

    async def broadcast(
        self,
        conversation_id: str,
        payload: dict[str, Any],
    ) -> None:
        sockets = list(
            self._connections.get(
                conversation_id,
                set(),
            )
        )

        disconnected: list[WebSocket] = []

        for socket in sockets:
            try:
                await socket.send_json(payload)
            except Exception:
                disconnected.append(socket)

        for socket in disconnected:
            self.disconnect(
                conversation_id,
                socket,
            )


manager = ChatConnectionManager()


@router.post(
    "",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Chat với AI agent",
    responses={
        502: {
            "model": ErrorResponse,
            "description": "Agent/LLM lỗi",
        }
    },
)
async def create_chat(
    request: ChatRequest,
    db: DbSession,
    user: CurrentUser,
) -> ChatResponse:
    return await chat_service.handle_chat(
        request.message,
        db=db,
        user_id=user.id,
        conversation_id=request.conversation_id,
        job_id=request.job_id,
        meeting_id=request.meeting_id,
        history=request.history,
    )


@router.get(
    "/conversations",
    response_model=list[ConversationSummaryResponse],
    summary="Danh sách hội thoại của người dùng",
)
def list_conversations(
    db: DbSession,
    user: CurrentUser,
) -> list[ConversationSummaryResponse]:
    return chat_service.list_conversations_for_user(
        db,
        user.id,
    )


@router.post(
    "/conversations",
    response_model=ConversationSummaryResponse,
    summary="Tạo hoặc mở một cuộc trò chuyện",
)
def create_conversation(
    payload: CreateConversationRequest,
    db: DbSession,
    user: CurrentUser,
) -> ConversationSummaryResponse:
    if payload.member_ids is not None:
        return chat_service.create_group_conversation(
            db,
            user.id,
            payload.member_ids,
            payload.name,
        )

    if payload.participant_id is None:
        raise BadRequestError("Thiếu participant_id")

    return chat_service.get_or_create_direct_conversation(
        db,
        user.id,
        payload.participant_id,
    )


@router.post(
    "/prewarm",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Hâm nóng trước container QueryRewriter trên Modal",
)
def prewarm_rewriter(user: CurrentUser) -> dict:
    """Gọi khi người dùng MỞ khung chat AI, trước lúc họ kịp gõ câu hỏi.

    Container Modal ngủ sau 5 phút không dùng, và câu hỏi đầu tiên sau đó phải chờ nạp
    Qwen 7B (~30-60s). Mở khung chat là tín hiệu sớm đáng tin: gần như luôn có câu hỏi
    theo sau, và người dùng còn mất vài giây gõ — đủ để model kịp sẵn sàng.

    Trả 202 ngay lập tức, KHÔNG chờ container lên. Hâm hỏng cũng không báo lỗi: đây là
    tối ưu độ trễ, hỏng thì chat vẫn chạy như cũ. Bên trong đã tự chặn gọi dồn (2 phút)
    nên bấm đóng/mở liên tục không biến thành nhiều lần thuê GPU.
    """
    # from src.services.modal_query_rewriter import prewarm_modal
    #
    # prewarm_modal("mở khung chat AI")
    return {"status": "accepted"}


@router.get(
    "/conversations/{conversation_id}/members",
    response_model=ConversationMembersResponse,
    summary="Danh sách thành viên nhóm",
)
def get_conversation_members(
    conversation_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> ConversationMembersResponse:
    return chat_service.get_group_members(
        db,
        user.id,
        conversation_id,
    )


@router.post(
    "/conversations/{conversation_id}/members",
    response_model=ConversationMembersResponse,
    summary="Thêm thành viên vào nhóm",
)
def add_conversation_member(
    conversation_id: uuid.UUID,
    payload: AddConversationMemberRequest,
    db: DbSession,
    user: CurrentUser,
) -> ConversationMembersResponse:
    return chat_service.add_group_member(
        db,
        user.id,
        conversation_id,
        payload.user_id,
    )


@router.delete(
    "/conversations/{conversation_id}/members/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Xóa thành viên khỏi nhóm",
)
def remove_conversation_member(
    conversation_id: uuid.UUID,
    member_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> None:
    chat_service.remove_group_member(
        db,
        user.id,
        conversation_id,
        member_id,
    )


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=list[MessageResponse],
    summary="Lấy lịch sử tin nhắn",
)
def get_messages(
    conversation_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> list[MessageResponse]:
    return chat_service.get_messages_for_conversation(
        db,
        user.id,
        conversation_id,
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageResponse,
    summary="Gửi tin nhắn văn bản",
)
async def send_message(
    conversation_id: uuid.UUID,
    payload: SendMessageRequest,
    db: DbSession,
    user: CurrentUser,
) -> MessageResponse:
    message = chat_service.create_message(
        db,
        user.id,
        conversation_id,
        payload,
    )

    await manager.broadcast(
        str(conversation_id),
        message.model_dump(mode="json"),
    )

    return message


@router.post(
    "/conversations/{conversation_id}/voice-messages",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Gửi tin nhắn thoại và lưu file trên Cloudflare R2",
)
async def send_voice_message(
    conversation_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    audio: UploadFile = File(
        ...,
        description="File âm thanh được ghi từ trình duyệt",
    ),
    duration_sec: int = Form(
        ...,
        ge=1,
        le=300,
        description="Thời lượng file ghi âm theo giây",
    ),
) -> MessageResponse:
    content_type = (audio.content_type or "").lower()

    allowed_content_types = {
        "audio/webm",
        "audio/webm;codecs=opus",
        "audio/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/ogg;codecs=opus",
    }

    base_content_type = content_type.split(
        ";",
        1,
    )[0]

    if content_type not in allowed_content_types and base_content_type not in allowed_content_types:
        raise BadRequestError("Chỉ chấp nhận file audio webm, m4a, mp3 hoặc ogg")

    audio_data = await audio.read(MAX_VOICE_FILE_SIZE + 1)

    await audio.close()

    if not audio_data:
        raise BadRequestError("File ghi âm không có dữ liệu")

    if len(audio_data) > MAX_VOICE_FILE_SIZE:
        raise BadRequestError("File ghi âm không được vượt quá 15 MB")

    message = chat_service.create_voice_message(
        db,
        user.id,
        conversation_id,
        audio_data=audio_data,
        content_type=content_type,
        duration_sec=duration_sec,
    )

    await manager.broadcast(
        str(conversation_id),
        message.model_dump(mode="json"),
    )

    return message


@router.get(
    "/messages/{message_id}/voice-insight",
    response_model=VoiceMessageInsightResponse,
    summary="Lấy transcript và tóm tắt của một tin nhắn voice",
)
def get_voice_insight(
    message_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> VoiceMessageInsightResponse:
    return chat_service.get_voice_message_insight(db, user.id, message_id)


@router.post(
    "/messages/{message_id}/voice-insight",
    response_model=VoiceMessageInsightResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Yêu cầu tóm tắt hoặc tóm tắt lại một tin nhắn voice",
)
def request_voice_insight(
    message_id: uuid.UUID,
    payload: VoiceInsightRequest,
    db: DbSession,
    user: CurrentUser,
) -> VoiceMessageInsightResponse:
    return chat_service.request_voice_message_insight(
        db,
        user.id,
        message_id,
        force=payload.force,
    )


@router.websocket("/ws")
async def chat_ws(
    websocket: WebSocket,
    conversation_id: str | None = None,
) -> None:
    if not conversation_id:
        await websocket.close(code=1008)
        return

    token = websocket.query_params.get("token")

    if not token:
        await websocket.close(code=1008)
        return

    try:
        payload = decode_access_token(token)
        user_id = payload.get("sub")

        if not user_id:
            await websocket.close(code=1008)
            return

    except Exception:
        await websocket.close(code=1008)
        return

    await manager.connect(
        conversation_id,
        websocket,
    )

    try:
        while True:
            await websocket.receive_text()

    except WebSocketDisconnect:
        manager.disconnect(
            conversation_id,
            websocket,
        )


# Phải nằm CUỐI FILE: hook bọc lại các route đã khai báo ở trên, nên `router` cần đủ
# route trước khi gọi. Đưa import lên đầu file là tách rời khỏi lời gọi đi cùng nó.
from src.services.memory_install import install_memory_hooks  # noqa: E402

install_memory_hooks(router)
