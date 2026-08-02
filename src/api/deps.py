"""Dependency dùng chung cho tầng API (FastAPI `Depends`).

Cách dùng trong endpoint:

    def my_endpoint(db: DbSession, user: CurrentUser): ...     # phải đăng nhập
    def admin_only(user: AdminUser): ...                        # phải là admin
"""

import uuid
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from src.core.exceptions import ForbiddenError, UnauthorizedError
from src.core.security import decode_access_token
from src.db.enums import UserRole
from src.db.models import User
from src.db.session import get_db
from src.services import auth_service

DbSession = Annotated[Session, Depends(get_db)]

# auto_error=False để tự trả lỗi theo format chung {"error": {...}} thay vì mặc định của FastAPI
_bearer_scheme = HTTPBearer(auto_error=False, description="Dán access token nhận được khi đăng nhập")
BearerToken = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]


def get_current_user(db: DbSession, credentials: BearerToken) -> User:
    """Lấy user từ access token ở header `Authorization: Bearer <token>`."""
    if credentials is None:
        raise UnauthorizedError("Thiếu access token", code="missing_token")

    payload = decode_access_token(credentials.credentials)
    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("Access token không hợp lệ", code="invalid_token") from exc

    user = auth_service.get_user_by_id(db, user_id)
    if user is None:
        raise UnauthorizedError("Tài khoản không tồn tại", code="user_not_found")
    if not user.is_active:
        raise UnauthorizedError("Tài khoản đã bị khoá", code="account_disabled")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    """Chặn endpoint chỉ dành cho admin (phân quyền cấp hệ thống — xem claude.md mục 3)."""
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Chỉ admin mới được thực hiện thao tác này")
    return user


AdminUser = Annotated[User, Depends(require_admin)]
