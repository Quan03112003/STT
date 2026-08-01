"""Endpoints của domain "chat" → tất cả nằm dưới `/api/v1/chat`.

MẪU CHUẨN cho 1 file endpoint, copy file này khi thêm domain mới:

1. Tạo `router = APIRouter(prefix="/<domain>", tags=["<Tên hiện trên Swagger>"])`
2. Mỗi handler: khai báo `response_model`, gọi service, KHÔNG viết logic dài ở đây.
3. Đăng ký router trong `src/api/routes.py`.
"""

from fastapi import APIRouter, status

from src.models.chat import ChatRequest, ChatResponse
from src.models.common import ErrorResponse
from src.services import chat_service

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post(
    "",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Chat với AI agent",
    responses={502: {"model": ErrorResponse, "description": "Agent/LLM lỗi"}},
)
async def create_chat(request: ChatRequest) -> ChatResponse:
    """Gửi 1 tin nhắn cho agent và nhận lại phản hồi.

    Endpoint chỉ làm 3 việc: nhận input (Pydantic tự validate) → gọi service →
    trả response. Mọi logic thật nằm ở `src/services/chat_service.py`.
    """
    return await chat_service.handle_chat(request.message)
