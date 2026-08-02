"""Theo dõi chi phí — `usage_logs` (xem `database.md` §6.5).

Chỉ GHI LOG mỗi lần gọi STT/LLM để cộng dồn chi phí sau này.
Phase 1 KHÔNG làm dashboard / cảnh báo / giới hạn.
"""

import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, Index, Integer, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from src.db.enums import UsageKind, pg_enum
from src.db.session import Base, CreatedAtMixin, uuid_pk


class UsageLog(CreatedAtMixin, Base):
    __tablename__ = "usage_logs"
    __table_args__ = (
        Index("ix_usage_logs_user_created", "user_id", "created_at"),
        Index("ix_usage_logs_kind_created", "kind", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )  # NULL nếu là job hệ thống
    kind: Mapped[UsageKind] = mapped_column(pg_enum(UsageKind, "usage_kind"), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)  # `phowhisper`, `openrouter`...
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)  # vd `PhoWhisper-large`
    audio_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)  # dùng cho kind=stt
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)  # dùng cho kind=llm
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # ước tính; PhoWhisper self-host để 0 (chỉ tốn compute)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    ref_type: Mapped[str | None] = mapped_column(String(32), nullable=True)  # `audio_job`/`message`/`meeting`
    ref_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
