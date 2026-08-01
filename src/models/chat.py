"""Schema (DTO) của domain "chat".

QUY ƯỚC:
- Mỗi domain 1 file: `chat.py`, `user.py`, `voice.py`... KHÔNG dồn hết vào 1 file.
- Tên class: `<Việc>Request` cho input, `<Việc>Response` cho output.
- Luôn có `Field(..., description=...)` — mô tả này hiện thẳng lên Swagger UI (/docs).
- File trong `models/` KHÔNG được import từ `api/` hay `services/` (tránh import vòng).
"""

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=5000, description="Tin nhắn từ user")


class ChatResponse(BaseModel):
    response: str = Field(..., description="Phản hồi từ agent")
    analysis: str = Field(default="", description="Phân tích nội bộ")
