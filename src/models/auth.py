"""Schema (DTO) của domain "auth" — input/output của các endpoint đăng nhập, đăng ký.

Đây là Pydantic schema, KHÁC với ORM model ở `src/db/models/user.py`.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from src.db.enums import UserRole


class RegisterRequest(BaseModel):
    email: EmailStr = Field(..., description="Email đăng nhập, không phân biệt hoa thường")
    password: str = Field(..., min_length=8, max_length=128, description="Mật khẩu, tối thiểu 8 ký tự")
    full_name: str = Field(..., min_length=1, max_length=255, description="Họ tên hiển thị")


class LoginRequest(BaseModel):
    email: EmailStr = Field(..., description="Email đã đăng ký")
    password: str = Field(..., min_length=1, max_length=128, description="Mật khẩu")


class UserResponse(BaseModel):
    """Thông tin user trả ra ngoài — KHÔNG bao giờ chứa `password_hash`."""

    model_config = ConfigDict(from_attributes=True)  # cho phép tạo thẳng từ ORM object

    id: uuid.UUID = Field(..., description="ID người dùng")
    email: EmailStr = Field(..., description="Email đăng nhập")
    full_name: str = Field(..., description="Họ tên hiển thị")
    avatar_url: str | None = Field(default=None, description="Ảnh đại diện (từ Google hoặc tự upload)")
    role: UserRole = Field(..., description="Phân quyền hệ thống: admin | user")
    is_active: bool = Field(..., description="Tài khoản còn hoạt động hay đã bị khoá")
    created_at: datetime = Field(..., description="Thời điểm tạo tài khoản")


class TokenResponse(BaseModel):
    """Refresh token KHÔNG nằm ở đây — nó được set vào httpOnly cookie."""

    access_token: str = Field(..., description="JWT, FE giữ trong memory và gắn vào header Authorization")
    token_type: str = Field(default="bearer", description="Luôn là `bearer`")
    expires_in: int = Field(..., description="Số giây còn sống của access token")
    user: UserResponse = Field(..., description="Thông tin người đang đăng nhập")


class GoogleAuthUrlResponse(BaseModel):
    authorization_url: str = Field(..., description="URL để FE điều hướng người dùng sang Google")
