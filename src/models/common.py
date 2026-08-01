"""Schema dùng chung cho nhiều domain (không thuộc riêng domain nào)."""

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    code: str = Field(..., description="Mã lỗi, ví dụ: not_found")
    message: str = Field(..., description="Mô tả lỗi cho người dùng")


class ErrorResponse(BaseModel):
    """Định dạng lỗi thống nhất toàn app (xem `src/core/exceptions.py`)."""

    error: ErrorDetail


class StatusResponse(BaseModel):
    status: str = Field(..., description="Trạng thái, ví dụ: ok / ready")
    detail: str = Field(default="", description="Thông tin thêm")
