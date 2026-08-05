"""Endpoints của domain "chat" → tất cả nằm dưới `/api/v1/chat`.

MẪU CHUẨN cho 1 file endpoint, copy file này khi thêm domain mới:

1. Tạo `router = APIRouter(prefix="/<domain>", tags=["<Tên hiện trên Swagger>"])`
2. Mỗi handler: khai báo `response_model`, gọi service, KHÔNG viết logic dài ở đây.
3. Đăng ký router trong `src/api/routes.py`.
"""

import json
import uuid
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from src.api.deps import CurrentUser, DbSession
from src.core.security import decode_access_token
from src.models.chat import AddConversationMemberRequest, ChatRequest, ChatResponse, ConversationMembersResponse, ConversationSummaryResponse, CreateConversationRequest, MessageResponse, SendMessageRequest
from src.models.common import ErrorResponse
from src.services import chat_service

router = APIRouter(prefix="/chat", tags=["Chat"])


class ChatConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = {}

    async def connect(self, conversation_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.setdefault(conversation_id, set()).add(websocket)

    def disconnect(self, conversation_id: str, websocket: WebSocket) -> None:
        sockets = self._connections.get(conversation_id)
        if sockets is None:
            return
        sockets.discard(websocket)
        if not sockets:
            self._connections.pop(conversation_id, None)

    async def broadcast(self, conversation_id: str, payload: dict[str, Any]) -> None:
        sockets = list(self._connections.get(conversation_id, set()))
        for socket in sockets:
            await socket.send_json(payload)


manager = ChatConnectionManager()


@router.post(
    "",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Chat với AI agent",
    responses={502: {"model": ErrorResponse, "description": "Agent/LLM lỗi"}},
)
async def create_chat(request: ChatRequest) -> ChatResponse:
    """Gửi 1 tin nhắn cho agent và nhận lại phản hồi."""
    return await chat_service.handle_chat(request.message)


@router.get(
    "/conversations",
    response_model=list[ConversationSummaryResponse],
    summary="Danh sách hội thoại của người dùng",
)
def list_conversations(db: DbSession, user: CurrentUser) -> list[ConversationSummaryResponse]:
    return chat_service.list_conversations_for_user(db, user.id)


@router.post(
    "/conversations",
    response_model=ConversationSummaryResponse,
    summary="Tạo hoặc mở một cuộc chat riêng",
)
def create_conversation(
    payload: CreateConversationRequest,
    db: DbSession,
    user: CurrentUser,
) -> ConversationSummaryResponse:
    if payload.member_ids is not None:
        return chat_service.create_group_conversation(db, user.id, payload.member_ids, payload.name)

    return chat_service.get_or_create_direct_conversation(db, user.id, payload.participant_id)


@router.get("/conversations/{conversation_id}/members", response_model=ConversationMembersResponse, summary="Danh sách thành viên nhóm")
def get_conversation_members(conversation_id: uuid.UUID, db: DbSession, user: CurrentUser) -> ConversationMembersResponse:
    return chat_service.get_group_members(db, user.id, conversation_id)


@router.post("/conversations/{conversation_id}/members", response_model=ConversationMembersResponse, summary="Thêm thành viên vào nhóm")
def add_conversation_member(
    conversation_id: uuid.UUID, payload: AddConversationMemberRequest, db: DbSession, user: CurrentUser
) -> ConversationMembersResponse:
    return chat_service.add_group_member(db, user.id, conversation_id, payload.user_id)


@router.delete("/conversations/{conversation_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Xóa thành viên khỏi nhóm")
def remove_conversation_member(conversation_id: uuid.UUID, member_id: uuid.UUID, db: DbSession, user: CurrentUser) -> None:
    chat_service.remove_group_member(db, user.id, conversation_id, member_id)


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=list[MessageResponse],
    summary="Lấy lịch sử tin nhắn của một cuộc trò chuyện",
)
def get_messages(
    conversation_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> list[MessageResponse]:
    return chat_service.get_messages_for_conversation(db, user.id, conversation_id)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageResponse,
    summary="Gửi tin nhắn và lưu vào database",
)
async def send_message(
    conversation_id: uuid.UUID,
    payload: SendMessageRequest,
    db: DbSession,
    user: CurrentUser,
) -> MessageResponse:
    message = chat_service.create_message(db, user.id, conversation_id, payload)
    await manager.broadcast(str(conversation_id), message.model_dump(mode="json"))
    return message


@router.websocket("/ws")
async def chat_ws(websocket: WebSocket, conversation_id: str | None = None) -> None:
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

    await manager.connect(conversation_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(conversation_id, websocket)
