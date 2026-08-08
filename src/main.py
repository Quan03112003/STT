"""Điểm khởi động ứng dụng (tương đương `Application.java` của Spring Boot).

File này CHỈ làm 4 việc — đừng viết logic nghiệp vụ hay endpoint mới ở đây:
  1. Tạo FastAPI app + lifespan (chạy lúc khởi động / tắt server)
  2. Gắn middleware (CORS...)
  3. Gắn router: `app.include_router(router, prefix="/api/v1")`
  4. Gắn exception handler

Chạy: `uvicorn src.main:app --reload` → http://localhost:8000/docs
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routes import router
from src.config import get_settings
from src.core.exceptions import register_exception_handlers
from src.core.logging import get_logger, setup_logging
from src.services.audio_pipeline_service import danh_dau_job_mo_coi

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Chạy 1 lần khi server start (trước `yield`) và khi stop (sau `yield`).

    Đây là chỗ để mở/đóng connection pool, load model, warm-up cache...
    """
    setup_logging()
    settings = get_settings()
    logger.info("Starting %s in %s mode", settings.app_name, settings.app_env)

    # Job AI chạy bằng BackgroundTasks nên chết theo tiến trình web. Dòng DB thì không —
    # nó kẹt ở `processing` và giao diện quay vòng vô tận. Dọn ngay lúc khởi động.
    mo_coi = danh_dau_job_mo_coi()
    if mo_coi:
        logger.warning("Đã đánh dấu lỗi cho %d audio job kẹt từ lần chạy trước", mo_coi)

    yield
    logger.info("Shutting down...")


app = FastAPI(
    title="AI20K Agent",
    description="AI Agent built with LangGraph",
    version="1.0.0",
    lifespan=lifespan,
)

settings = get_settings()

origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)

# Tất cả API nghiệp vụ nằm dưới /api/v1 — xem src/api/routes.py
app.include_router(router, prefix="/api/v1")


@app.get("/health", tags=["Health"])
async def health():
    """Liveness probe cho Docker / Render — cố tình để ở gốc, không có version."""
    return {"status": "ok", "env": settings.app_env}
