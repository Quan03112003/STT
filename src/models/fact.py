"""Schema (DTO) của domain "fact" — duyệt các mục Fact Extractor gắn cờ Human-in-the-loop."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FactUpdateRequest(BaseModel):
    """Payload `PATCH /facts/{id}` — người dùng nghe lại audio gốc rồi chốt giá trị.

    `needs_review` bắt buộc gửi `False`: endpoint này CHỈ dùng để duyệt, không dùng để tự
    đặt một fact đang sạch thành "cần xem lại" (muốn vậy thì đó là việc của Fact Extractor).
    """

    content: str = Field(..., min_length=1, max_length=5000, description="Nội dung đã người dùng xác nhận")
    due_date: date | None = Field(default=None, description="Hạn đã chốt; null = không có hạn")
    needs_review: Literal[False] = Field(
        default=False, description="Luôn False — gửi giá trị khác sẽ bị từ chối"
    )


class FactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    content: str
    due_date: date | None
    confidence: float
    needs_review: bool
    review_fields: list[str]
    owner_user_id: uuid.UUID | None
    source_type: str
    source_id: uuid.UUID
    conversation_id: uuid.UUID | None
    created_at: datetime
