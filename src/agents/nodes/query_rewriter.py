"""Query Rewriter — bắt buộc trước khi search.

Trong chat, câu hỏi thật gần như luôn là follow-up ("vậy còn cái đó?"). Không viết lại
thành truy vấn độc lập thì retrieval vô dụng.
"""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from src.services.llm import ainvoke_ket_qua, get_structured_llm

logger = logging.getLogger(__name__)

REWRITE_PROMPT = """Bạn viết lại câu hỏi của người dùng thành một truy vấn tìm kiếm ĐỘC LẬP
trên bộ nhớ sự kiện cuộc họp (tiếng Việt).

Yêu cầu:
- Đủ danh từ riêng (tên người, dự án, công nghệ, ngày) — cấm đại từ "cái đó / anh ấy / việc kia"
  trừ khi lịch sử không cho biết đó là gì (khi đó giữ nguyên câu gốc).
- Một câu, không giải thích, không dấu hỏi bắt buộc.
- Nếu câu đã độc lập thì giữ nguyên ý, chỉ làm rõ.

Lịch sử gần đây (có thể trống):
{history}

Câu hiện tại:
{message}
"""


class RewrittenQuery(BaseModel):
    query: str = Field(description="Truy vấn tìm kiếm độc lập, tiếng Việt, đủ danh từ riêng")


async def rewrite_query(message: str, history: str = "") -> str:
    """Lỗi LLM → trả về câu gốc, không chặn chat."""
    text = message.strip()
    if not text:
        return ""
    try:
        llm = get_structured_llm(RewrittenQuery, temperature=0.0)
        prompt = REWRITE_PROMPT.format(history=history.strip() or "(không có)", message=text)
        kq: RewrittenQuery = await ainvoke_ket_qua(llm, prompt, ten="QueryRewriter")
        out = (kq.query or "").strip()
        return out or text
    except Exception as exc:
        logger.warning("Query Rewriter bỏ qua, dùng câu gốc: %s", exc)
        return text
