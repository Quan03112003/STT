"""Exception dùng chung của toàn app + handler đăng ký vào FastAPI.

QUY TẮC (rất quan trọng, mọi người làm đúng để code không rối):

- Tầng service / agent / node: raise `AppError` (hoặc lớp con) — KHÔNG raise `HTTPException`.
  Lý do: service không nên biết gì về HTTP, để còn tái sử dụng được ở chỗ khác (CLI, worker...).
- Tầng API (endpoints): chỉ raise `HTTPException` khi lỗi thuần về HTTP (401, 403, 404 đơn giản).
- `register_exception_handlers(app)` trong `main.py` sẽ đổi `AppError` thành JSON thống nhất:

      {"error": {"code": "not_found", "message": "Không tìm thấy hội thoại"}}
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from src.core.logging import get_logger

logger = get_logger(__name__)


class AppError(Exception):
    """Lỗi nghiệp vụ của app. Kế thừa lớp này để tạo lỗi cụ thể."""

    status_code: int = 500
    code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(AppError):
    """Không tìm thấy tài nguyên (user, hội thoại, file...)."""

    status_code = 404
    code = "not_found"


class BadRequestError(AppError):
    """Dữ liệu đầu vào hợp lệ về mặt kiểu nhưng sai về nghiệp vụ."""

    status_code = 400
    code = "bad_request"


class UnauthorizedError(AppError):
    """Chưa đăng nhập, sai mật khẩu, token hết hạn / bị thu hồi."""

    status_code = 401
    code = "unauthorized"


class ForbiddenError(AppError):
    """Đã đăng nhập nhưng không đủ quyền (ví dụ endpoint chỉ dành cho admin)."""

    status_code = 403
    code = "forbidden"


class ConflictError(AppError):
    """Dữ liệu bị trùng (email đã đăng ký, tên nhóm đã tồn tại...)."""

    status_code = 409
    code = "conflict"


class ExternalServiceError(AppError):
    """Gọi dịch vụ ngoài thất bại (OpenAI, Whisper, S3...)."""

    status_code = 502
    code = "external_service_error"


def register_exception_handlers(app: FastAPI) -> None:
    """Gắn handler vào app. Gọi 1 lần duy nhất trong `src/main.py`."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        # exc.message la thong bao than thien da co chu dich (raise ... from exc) —
        # log them __cause__ (loi goc bi bat, vd RedisError that su) de debug tren
        # production khong can Shell (Shell can tra phi tren Render free tier).
        logger.warning(
            "AppError at %s: %s (cause: %r)", request.url.path, exc.message, exc.__cause__
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # Lỗi ngoài dự kiến: log full traceback nhưng KHÔNG trả chi tiết ra ngoài.
        logger.exception("Unhandled error at %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "Có lỗi xảy ra, vui lòng thử lại."}},
        )
