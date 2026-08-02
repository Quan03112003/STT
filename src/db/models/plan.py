"""Module Lập kế hoạch AI — `plans`, `plan_items`, `plan_sources` (xem `database.md` §5).

AI đề xuất kế hoạch từ dữ liệu đã có (tóm tắt MP3 + tin nhắn); user duyệt/sửa
trước khi áp dụng → `status = draft | approved`.
"""

import uuid
from datetime import date

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.enums import PlanSourceType, PlanStatus, pg_enum
from src.db.session import Base, TimestampMixin, uuid_pk


class Plan(TimestampMixin, Base):
    __tablename__ = "plans"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[PlanStatus] = mapped_column(
        pg_enum(PlanStatus, "plan_status"), nullable=False, default=PlanStatus.DRAFT
    )

    items: Mapped[list["PlanItem"]] = relationship(back_populates="plan", cascade="all, delete-orphan")
    sources: Mapped[list["PlanSource"]] = relationship(back_populates="plan", cascade="all, delete-orphan")


class PlanItem(Base):
    """Từng đầu việc trong kế hoạch."""

    __tablename__ = "plan_items"
    __table_args__ = (Index("ix_plan_items_plan_order", "plan_id", "order_index"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("plans.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    plan: Mapped["Plan"] = relationship(back_populates="items")


class PlanSource(Base):
    """Truy vết nguồn dữ liệu AI dựa vào (đa hình → không đặt FK cứng cho `source_id`)."""

    __tablename__ = "plan_sources"
    __table_args__ = (Index("ix_plan_sources_source", "source_type", "source_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("plans.id", ondelete="CASCADE"), nullable=False)
    source_type: Mapped[PlanSourceType] = mapped_column(pg_enum(PlanSourceType, "plan_source_type"), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)  # id ở `audio_jobs` hoặc `messages`

    plan: Mapped["Plan"] = relationship(back_populates="sources")
