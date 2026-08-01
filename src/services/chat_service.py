"""Business logic của domain "chat".

TẦNG SERVICE LÀ GÌ: nơi chứa logic nghiệp vụ, đứng giữa API và agent/DB.

Nguyên tắc:
- KHÔNG import `fastapi` ở đây (không `Request`, không `HTTPException`).
  Service không biết gì về HTTP → tái sử dụng được cho worker, CLI, test.
- Lỗi thì raise `AppError` trong `src/core/exceptions.py`.
- Endpoint gọi service, service gọi agent/DB/API ngoài — không nhảy cóc.
"""

from src.agents.graph import agent
from src.core.exceptions import ExternalServiceError
from src.core.logging import get_logger
from src.models.chat import ChatResponse

logger = get_logger(__name__)


async def handle_chat(message: str) -> ChatResponse:
    """Đưa tin nhắn của user qua LangGraph agent và trả về câu trả lời."""
    logger.info("Xử lý chat, độ dài message=%d", len(message))

    try:
        result = await agent.ainvoke({"query": message})
    except Exception as exc:  # lỗi từ LLM / network
        raise ExternalServiceError(f"Agent xử lý thất bại: {exc}") from exc

    return ChatResponse(
        response=result.get("response", ""),
        analysis=result.get("analysis", ""),
    )
