"""Nhật ký mỗi lần gọi LLM của một agent, gắn với user khi xác định được."""

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from src.db.session import Base, CreatedAtMixin, uuid_pk


class AgentInvocation(CreatedAtMixin, Base):
    __tablename__ = "agent_invocations"
    __table_args__ = (
        Index("ix_agent_invocations_agent_created", "agent_key", "created_at"),
        Index(
            "ix_agent_invocations_user_agent_created",
            "user_id",
            "agent_key",
            "created_at",
        ),
    )

    id = uuid_pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    agent_key: Mapped[str] = mapped_column(String(64), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    input_tokens: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    output_tokens: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
