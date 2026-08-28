"""Điểm khởi động ứng dụng (tương đương `Application.java` của Spring Boot).

File này CHỈ làm 4 việc — đừng viết logic nghiệp vụ hay endpoint mới ở đây:
  1. Tạo FastAPI app + lifespan (chạy lúc khởi động / tắt server)
  2. Gắn middleware (CORS...)
  3. Gắn router: `app.include_router(router, prefix="/api/v1")`
  4. Gắn exception handler

Chạy: `uvicorn src.main:app --reload` → http://localhost:8000/docs
"""

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routes import router
from src.config import get_settings
from src.core.exceptions import register_exception_handlers
from src.core.logging import get_logger, setup_logging
from src.queue import redis_song

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Chạy 1 lần khi server start (trước `yield`) và khi stop (sau `yield`).

    Đây là chỗ để mở/đóng connection pool, load model, warm-up cache...
    """
    setup_logging()
    settings = get_settings()
    logger.info("Starting %s in %s mode", settings.app_name, settings.app_env)

    # Job nền giờ chạy ở worker RQ riêng, KHÔNG dọn job `processing` lúc khởi động nữa:
    # restart web trong lúc worker đang chạy là bình thường, dọn ở đây là giết oan.
    # Việc phát hiện job chết chuyển sang `job_status_service.doi_chieu_voi_rq()`.
    if not redis_song():
        logger.warning(
            "Không kết nối được Redis (%s) — nút chạy STT/tóm tắt sẽ báo lỗi. "
            "Bật bằng: docker compose up -d redis",
            settings.redis_url,
        )

    # Chỉ dùng khi deploy 1 service duy nhất (vd. Render free, không có Background
    # Worker riêng) — xem `run_worker_in_process` ở src/config.py. Mặc định tắt: nơi
    # có worker riêng (`scripts/rq_worker.py` qua dev.sh / Render worker service) thì
    # KHÔNG bật, kẻo chạy trùng 2 worker cùng nghe 1 queue.
    if settings.run_worker_in_process:
        from scripts.rq_worker import run_worker

        logger.warning(
            "run_worker_in_process=True — chạy RQ worker bằng thread nền trong tiến "
            "trình web. Job đang xử lý sẽ mất nếu dyno bị restart giữa chừng."
        )

        def _chay_worker_nen() -> None:
            try:
                # install_signal_handlers=False BẮT BUỘC: RQ mặc định cài SIGINT/
                # SIGTERM, mà Python chỉ cho cài signal handler ở main thread. Đây
                # là thread nền -> không tắt thì crash ngay dòng đầu, job nằm hàng
                # đợi mãi không ai xử lý (đã gặp thật, không log lỗi rõ ràng vì
                # exception chết trong thread, không lan lên tiến trình chính).
                run_worker(burst=False, install_signal_handlers=False)
            except Exception:
                logger.exception("Worker nền (run_worker_in_process) crash")

        threading.Thread(target=_chay_worker_nen, daemon=True, name="rq-worker-inproc").start()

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
