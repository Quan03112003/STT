"""Kết nối DB + lớp cha cho mọi ORM model.

QUY ƯỚC (xem `database.md` §0):
- PK: UUID (sinh ở Python bằng `uuid4` → chạy được cả Postgres lẫn SQLite khi test).
- Thời gian: `TIMESTAMPTZ` (UTC), lấy giờ từ DB qua `func.now()`.
- Mọi bảng kế thừa `Base`; thêm `CreatedAtMixin` hoặc `TimestampMixin` cho cột thời gian chuẩn.
"""

import uuid
from collections.abc import Generator
from datetime import datetime

from sqlalchemy import DateTime, Uuid, create_engine, func
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from src.config import get_settings

settings = get_settings()
_connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}

# pool_recycle=300: bỏ kết nối đã nằm trong pool quá 5 phút thay vì tái dùng. Job STT
# chờ Modal nhiều phút liền không chạm DB; đã từng gặp "SSL connection has been closed
# unexpectedly" ở commit ngay sau đó.
#
# ĐO THẬT (2026-08-18): kết nối Neon nằm im 400 giây vẫn sống, nên nguyên nhân lần đó
# nhiều khả năng là đứt mạng nhất thời chứ không phải Neon chủ động đóng. Giữ hai tham
# số này làm lớp phòng thủ; KHÔNG thả kết nối tay trong lúc chờ — cách đó làm mọi
# object ORM detached và sinh DetachedInstanceError (đã thử và hoàn nguyên).
engine = create_engine(
    settings.database_url,
    connect_args=_connect_args,
    pool_pre_ping=True,
    pool_recycle=300,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    """Lớp cha cho mọi ORM model."""


def uuid_pk() -> Mapped[uuid.UUID]:
    """Cột khóa chính UUID dùng chung cho mọi bảng."""
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


class CreatedAtMixin:
    """Chỉ có `created_at` — dùng cho bảng append-only (log, note, tin nhắn...)."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class TimestampMixin(CreatedAtMixin):
    """`created_at` + `updated_at` tự cập nhật khi UPDATE."""

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


def get_db() -> Generator[Session, None, None]:
    """Mở 1 session cho mỗi request, đóng lại khi request xong."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
