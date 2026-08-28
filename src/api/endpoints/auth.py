"""Endpoints của domain "auth" → tất cả nằm dưới `/api/v1/auth`.

Luồng token (theo mục 3 của claude.md):
- Access token trả trong body → FE giữ trong memory, gắn vào `Authorization: Bearer`.
- Refresh token đặt trong **httpOnly cookie** → JS không đọc được, tránh bị XSS lấy mất.
  Cookie giới hạn `path=/api/v1/auth` nên chỉ gửi kèm khi gọi chính các endpoint auth.
"""

import secrets

from fastapi import APIRouter, Cookie, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from src.api.deps import AdminUser, CurrentUser, DbSession
from src.config import get_settings
from src.core.exceptions import UnauthorizedError
from src.models.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse
from src.models.common import ErrorResponse
from src.services import auth_service

router = APIRouter(prefix="/auth", tags=["Auth"])

REFRESH_COOKIE_NAME = "refresh_token"
OAUTH_STATE_COOKIE_NAME = "oauth_state"
COOKIE_PATH = "/api/v1/auth"
_STATE_MAX_AGE_SECONDS = 600  # state chống CSRF chỉ cần sống đủ 1 vòng redirect


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Đăng ký bằng email + mật khẩu",
    responses={409: {"model": ErrorResponse, "description": "Email đã được đăng ký"}},
)
def register(payload: RegisterRequest, request: Request, response: Response, db: DbSession) -> TokenResponse:
    """Tạo tài khoản mới và đăng nhập luôn."""
    user = auth_service.register_user(db, payload.email, payload.password, payload.full_name)
    tokens, refresh_token = auth_service.issue_tokens(db, user, request.headers.get("user-agent"))
    _set_refresh_cookie(response, refresh_token)
    return tokens


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Đăng nhập bằng email + mật khẩu",
    responses={401: {"model": ErrorResponse, "description": "Sai thông tin đăng nhập"}},
)
def login(payload: LoginRequest, request: Request, response: Response, db: DbSession) -> TokenResponse:
    user = auth_service.authenticate_user(db, payload.email, payload.password)
    tokens, refresh_token = auth_service.issue_tokens(db, user, request.headers.get("user-agent"))
    _set_refresh_cookie(response, refresh_token)
    return tokens


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Lấy access token mới bằng refresh token trong cookie",
    responses={401: {"model": ErrorResponse, "description": "Refresh token sai / hết hạn / đã thu hồi"}},
)
def refresh(
    request: Request,
    response: Response,
    db: DbSession,
    refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
) -> TokenResponse:
    """Rotation: mỗi lần refresh sẽ thu hồi token cũ và phát token mới."""
    if not refresh_token:
        raise UnauthorizedError("Thiếu refresh token", code="missing_token")

    tokens, new_refresh_token = auth_service.rotate_refresh_token(db, refresh_token, request.headers.get("user-agent"))
    _set_refresh_cookie(response, new_refresh_token)
    return tokens


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Đăng xuất — thu hồi refresh token và xoá cookie",
)
def logout(
    response: Response,
    db: DbSession,
    refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
) -> None:
    """Gọi được cả khi token đã hết hạn — luôn trả 204 để FE cứ việc xoá state."""
    auth_service.revoke_refresh_token(db, refresh_token)
    response.delete_cookie(REFRESH_COOKIE_NAME, path=COOKIE_PATH)


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Thông tin người đang đăng nhập",
    responses={401: {"model": ErrorResponse, "description": "Chưa đăng nhập"}},
)
def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)


@router.get(
    "/contacts",
    response_model=list[UserResponse],
    summary="Danh sách người dùng để bắt đầu chat riêng",
    responses={401: {"model": ErrorResponse, "description": "Chưa đăng nhập"}},
)
def list_contacts(
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, description="Tìm theo tên hoặc email"),
) -> list[UserResponse]:
    """Trả danh sách người dùng khác đang hoạt động để hiện trong sidebar chat."""
    users = auth_service.list_users(db, limit=limit, offset=offset)
    normalized_search = (search or "").strip().lower()
    filtered = [
        u
        for u in users
        if u.id != user.id and u.is_active and (
            not normalized_search
            or normalized_search in u.full_name.lower()
            or normalized_search in u.email.lower()
        )
    ]
    return [UserResponse.model_validate(u) for u in filtered]


@router.get(
    "/users",
    response_model=list[UserResponse],
    summary="Danh sách người dùng (chỉ admin)",
    responses={403: {"model": ErrorResponse, "description": "Không phải admin"}},
)
def list_users(
    db: DbSession,
    _admin: AdminUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[UserResponse]:
    """Ví dụ endpoint chỉ dành cho `role=admin` — dùng để kiểm chứng phân quyền."""
    users = auth_service.list_users(db, limit=limit, offset=offset)
    return [UserResponse.model_validate(u) for u in users]


# ---------------------------------------------------------------- Google OAuth2


@router.get(
    "/google/login",
    summary="Chuyển hướng sang Google để đăng nhập",
    response_class=RedirectResponse,
    status_code=status.HTTP_307_TEMPORARY_REDIRECT,
)
def google_login() -> RedirectResponse:
    """FE chỉ cần trỏ trình duyệt tới endpoint này."""
    state = secrets.token_urlsafe(24)
    redirect = RedirectResponse(auth_service.build_google_authorization_url(state))
    # Lưu state vào cookie để đối chiếu ở callback → chặn CSRF
    redirect.set_cookie(
        OAUTH_STATE_COOKIE_NAME,
        state,
        max_age=_STATE_MAX_AGE_SECONDS,
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
        path=COOKIE_PATH,
    )
    return redirect


@router.get(
    "/google/callback",
    summary="Google gọi ngược về đây sau khi người dùng đồng ý",
    response_class=RedirectResponse,
)
def google_callback(
    db: DbSession,
    request: Request,
    code: str = Query(..., description="Authorization code do Google cấp"),
    state: str = Query(..., description="State để đối chiếu với cookie"),
    oauth_state: str | None = Cookie(default=None, alias=OAUTH_STATE_COOKIE_NAME),
) -> RedirectResponse:
    """Đổi code lấy tài khoản, set refresh cookie rồi đưa người dùng về frontend.

    Access token KHÔNG kèm trong URL redirect (tránh lọt vào lịch sử trình duyệt / log).
    FE sau khi về trang callback chỉ cần gọi `POST /api/v1/auth/refresh` để lấy access token.
    """
    if not oauth_state or not secrets.compare_digest(oauth_state, state):
        raise UnauthorizedError("State không khớp, nghi ngờ CSRF", code="invalid_state")

    user = auth_service.login_with_google(db, code)
    _, refresh_token = auth_service.issue_tokens(db, user, request.headers.get("user-agent"))

    redirect = RedirectResponse(f"{get_settings().frontend_url}/auth/callback")
    _set_refresh_cookie(redirect, refresh_token)
    redirect.delete_cookie(OAUTH_STATE_COOKIE_NAME, path=COOKIE_PATH)
    return redirect


# ---------------------------------------------------------------- helper


def _set_refresh_cookie(response: Response, token: str) -> None:
    """Đặt refresh token vào httpOnly cookie (không bao giờ trả trong response body).

    `samesite="none"` BẮT BUỘC vì FE (`p-034-frontend-*.onrender.com`) và BE
    (`p-034-*.onrender.com`) là 2 domain khác nhau → mọi `fetch()` gọi `/auth/refresh`
    là cross-site. `SameSite=Lax` (giá trị cũ) chặn cookie trên cross-site fetch (chỉ cho
    qua top-level GET navigation), nên F5/refresh luôn nhận `refresh_token=None` dù cookie
    vẫn còn trong trình duyệt. `SameSite=None` bắt buộc đi kèm `Secure` — đã có sẵn qua
    `cookie_secure` (True khi APP_ENV=production, tức luôn đúng trên Render vì chỉ chạy HTTPS).
    """
    settings = get_settings()
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        token,
        max_age=settings.refresh_token_expire_days * 24 * 3600,
        httponly=True,
        secure=settings.cookie_secure,  # chỉ gửi qua HTTPS khi APP_ENV=production
        samesite="none" if settings.cookie_secure else "lax",
        path=COOKIE_PATH,
    )
