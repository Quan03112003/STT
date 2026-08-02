"""Business logic của domain "auth": đăng ký, đăng nhập, refresh, thu hồi token, Google OAuth2.

Theo quy ước tầng service (xem `src/services/chat_service.py`):
- KHÔNG import `fastapi`, không biết gì về cookie/header — việc đó là của endpoint.
- Lỗi nghiệp vụ thì raise `AppError` trong `src/core/exceptions.py`.
- Nhận `Session` từ ngoài truyền vào, không tự mở session.
"""

import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import (
    ConflictError,
    ExternalServiceError,
    UnauthorizedError,
)
from src.core.logging import get_logger
from src.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    refresh_token_expires_at,
    verify_password,
)
from src.db.enums import OAuthProvider
from src.db.models import OAuthAccount, RefreshToken, User
from src.models.auth import TokenResponse, UserResponse

logger = get_logger(__name__)

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v3/userinfo"


# ---------------------------------------------------------------- đăng ký / đăng nhập


def register_user(db: Session, email: str, password: str, full_name: str) -> User:
    """Tạo tài khoản mới bằng email + mật khẩu."""
    normalized = _normalize_email(email)
    if _find_by_email(db, normalized) is not None:
        raise ConflictError("Email này đã được đăng ký")

    user = User(
        email=normalized,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info("Đăng ký user mới id=%s", user.id)
    return user


def authenticate_user(db: Session, email: str, password: str) -> User:
    """Kiểm tra email + mật khẩu, trả về user nếu hợp lệ."""
    user = _find_by_email(db, _normalize_email(email))

    # Thông báo lỗi giống hệt nhau cho mọi trường hợp sai, tránh lộ email nào đã tồn tại
    if user is None or not verify_password(password, user.password_hash or ""):
        raise UnauthorizedError("Email hoặc mật khẩu không đúng", code="invalid_credentials")
    if not user.is_active:
        raise UnauthorizedError("Tài khoản đã bị khoá", code="account_disabled")
    return user


def get_user_by_id(db: Session, user_id: uuid.UUID) -> User | None:
    return db.get(User, user_id)


def list_users(db: Session, *, limit: int = 50, offset: int = 0) -> list[User]:
    """Danh sách user, mới nhất trước (dùng cho màn hình quản trị)."""
    stmt = select(User).order_by(User.created_at.desc()).limit(limit).offset(offset)
    return list(db.scalars(stmt).all())


# ---------------------------------------------------------------- token


def issue_tokens(db: Session, user: User, user_agent: str | None = None) -> tuple[TokenResponse, str]:
    """Phát cặp token sau khi đăng nhập thành công.

    Trả về `(TokenResponse, refresh_token_gốc)`. Endpoint chịu trách nhiệm nhét
    refresh token gốc vào httpOnly cookie — service không đụng tới cookie.
    """
    access_token, expires_in = create_access_token(user.id, user.role.value)
    raw_refresh = _store_refresh_token(db, user, user_agent)

    payload = TokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserResponse.model_validate(user),
    )
    return payload, raw_refresh


def rotate_refresh_token(db: Session, raw_token: str, user_agent: str | None = None) -> tuple[TokenResponse, str]:
    """Đổi refresh token cũ lấy cặp token mới (rotation) — token cũ bị thu hồi ngay."""
    record = _find_valid_refresh_token(db, raw_token)
    user = db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Tài khoản không còn hiệu lực", code="account_disabled")

    record.revoked_at = datetime.now(UTC)
    db.flush()
    return issue_tokens(db, user, user_agent)


def revoke_refresh_token(db: Session, raw_token: str | None) -> None:
    """Thu hồi refresh token khi logout. Token sai/hết hạn thì bỏ qua, không báo lỗi."""
    if not raw_token:
        return
    record = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_token)))
    if record is not None and record.revoked_at is None:
        record.revoked_at = datetime.now(UTC)
        db.commit()


def revoke_all_refresh_tokens(db: Session, user_id: uuid.UUID) -> int:
    """Thu hồi mọi phiên của 1 user (đổi mật khẩu, admin khoá tài khoản...)."""
    now = datetime.now(UTC)
    records = db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    ).all()
    for record in records:
        record.revoked_at = now
    db.commit()
    return len(records)


# ---------------------------------------------------------------- Google OAuth2


def build_google_authorization_url(state: str) -> str:
    """Dựng URL đưa người dùng sang Google (bước 1 của flow authorization code)."""
    settings = get_settings()
    if not settings.google_client_id:
        raise ExternalServiceError("Chưa cấu hình GOOGLE_CLIENT_ID trong .env")

    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,  # chống CSRF, đối chiếu lại ở callback
        "access_type": "offline",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTH_ENDPOINT}?{urlencode(params)}"


def login_with_google(db: Session, code: str) -> User:
    """Bước 2: đổi `code` lấy token của Google → lấy thông tin user → tạo/liên kết tài khoản."""
    profile = _fetch_google_profile(code)

    google_sub = profile.get("sub")
    email = profile.get("email")
    if not google_sub or not email:
        raise ExternalServiceError("Google không trả về đủ thông tin tài khoản")

    account = db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == OAuthProvider.GOOGLE,
            OAuthAccount.provider_account_id == google_sub,
        )
    )
    if account is not None:
        user = db.get(User, account.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("Tài khoản đã bị khoá", code="account_disabled")
        return user

    # Chưa từng đăng nhập Google: liên kết vào user cùng email nếu có, không thì tạo mới
    user = _find_by_email(db, _normalize_email(email))
    if user is None:
        user = User(
            email=_normalize_email(email),
            password_hash=None,  # tài khoản chỉ dùng Google, chưa đặt mật khẩu
            full_name=profile.get("name") or email.split("@")[0],
            avatar_url=profile.get("picture"),
        )
        db.add(user)
        db.flush()
    elif not user.is_active:
        raise UnauthorizedError("Tài khoản đã bị khoá", code="account_disabled")

    db.add(
        OAuthAccount(
            user_id=user.id,
            provider=OAuthProvider.GOOGLE,
            provider_account_id=google_sub,
        )
    )
    db.commit()
    db.refresh(user)
    logger.info("Liên kết Google cho user id=%s", user.id)
    return user


def _fetch_google_profile(code: str) -> dict:
    """Gọi Google: đổi code lấy access token, rồi lấy hồ sơ người dùng."""
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise ExternalServiceError("Chưa cấu hình GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET trong .env")

    try:
        with httpx.Client(timeout=10.0) as http:
            token_resp = http.post(
                GOOGLE_TOKEN_ENDPOINT,
                data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": settings.google_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if token_resp.status_code != 200:
                logger.warning("Google từ chối đổi code: %s", token_resp.text)
                raise UnauthorizedError("Mã đăng nhập Google không hợp lệ hoặc đã dùng rồi")

            access_token = token_resp.json().get("access_token")
            if not access_token:
                raise ExternalServiceError("Google không trả về access_token")

            # Lấy hồ sơ trực tiếp từ Google qua HTTPS nên không cần tự verify chữ ký id_token
            profile_resp = http.get(
                GOOGLE_USERINFO_ENDPOINT,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if profile_resp.status_code != 200:
                raise ExternalServiceError("Không lấy được thông tin tài khoản Google")
            return profile_resp.json()
    except httpx.HTTPError as exc:
        raise ExternalServiceError(f"Không kết nối được tới Google: {exc}") from exc


# ---------------------------------------------------------------- helper nội bộ


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _find_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email))


def _store_refresh_token(db: Session, user: User, user_agent: str | None) -> str:
    """Lưu HASH của refresh token xuống DB, trả về token gốc cho caller."""
    raw_token = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_token),
            expires_at=refresh_token_expires_at(),
            user_agent=(user_agent or "")[:512] or None,
        )
    )
    db.commit()
    return raw_token


def _find_valid_refresh_token(db: Session, raw_token: str) -> RefreshToken:
    record = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_token)))
    if record is None:
        raise UnauthorizedError("Refresh token không hợp lệ", code="invalid_token")
    if record.revoked_at is not None:
        raise UnauthorizedError("Refresh token đã bị thu hồi", code="token_revoked")
    if _as_utc(record.expires_at) <= datetime.now(UTC):
        raise UnauthorizedError("Refresh token đã hết hạn", code="token_expired")
    return record


def _as_utc(value: datetime) -> datetime:
    """SQLite trả datetime không kèm timezone — gán UTC để so sánh được với `now(UTC)`."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
