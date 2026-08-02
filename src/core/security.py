"""Hàm mật mã dùng chung: hash mật khẩu, phát/giải mã JWT, sinh refresh token.

Chỉ chứa thao tác thuần tuý — KHÔNG truy cập DB, KHÔNG biết gì về HTTP.
Nghiệp vụ đăng nhập/đăng ký nằm ở `src/services/auth_service.py`.

Thiết kế theo mục 3 của claude.md:
- Access token: JWT stateless, sống ngắn (mặc định 15 phút), FE giữ trong memory.
- Refresh token: chuỗi ngẫu nhiên (KHÔNG phải JWT), để trong httpOnly cookie,
  DB chỉ lưu SHA-256 của nó để đối chiếu và thu hồi.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt

from src.config import get_settings
from src.core.exceptions import UnauthorizedError

# bcrypt chỉ dùng 72 byte đầu; cắt trước để mật khẩu dài không bị lỗi ở bcrypt 5.x
_BCRYPT_MAX_BYTES = 72
_ACCESS_TOKEN_TYPE = "access"


def hash_password(password: str) -> str:
    """Băm mật khẩu bằng bcrypt (đã kèm salt ngẫu nhiên bên trong chuỗi kết quả)."""
    raw = password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    return bcrypt.hashpw(raw, bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """So khớp mật khẩu người dùng nhập với hash trong DB."""
    if not password_hash:
        return False
    raw = password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    try:
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except ValueError:
        # hash trong DB hỏng/không đúng định dạng bcrypt
        return False


def create_access_token(user_id: uuid.UUID, role: str) -> tuple[str, int]:
    """Phát access token. Trả về `(token, số giây còn sống)`."""
    settings = get_settings()
    expires_in = settings.access_token_expire_minutes * 60
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),  # chuẩn JWT: subject = id người dùng
        "role": role,
        "type": _ACCESS_TOKEN_TYPE,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, expires_in


def decode_access_token(token: str) -> dict[str, Any]:
    """Giải mã + kiểm tra hạn của access token, sai thì raise `UnauthorizedError`."""
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token đã hết hạn", code="token_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Access token không hợp lệ", code="invalid_token") from exc

    if payload.get("type") != _ACCESS_TOKEN_TYPE:
        # chặn việc lấy token loại khác (nếu sau này có) đem dùng làm access token
        raise UnauthorizedError("Sai loại token", code="invalid_token")
    return payload


def generate_refresh_token() -> str:
    """Sinh refresh token ngẫu nhiên (chỉ trả cho client qua httpOnly cookie)."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """SHA-256 của refresh token — đây mới là thứ được lưu xuống DB.

    Dùng SHA-256 (không phải bcrypt) vì token vốn đã ngẫu nhiên đủ mạnh, và cần
    tra cứu theo hash bằng index nên phải băm tất định.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def refresh_token_expires_at() -> datetime:
    """Mốc hết hạn của refresh token tính từ bây giờ."""
    return datetime.now(UTC) + timedelta(days=get_settings().refresh_token_expire_days)
