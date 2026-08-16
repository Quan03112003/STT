"""Module Nhắn tin — `conversations`, `conversation_members`, `messages`, `message_summaries`.

Xem `database.md` §3. Cả 3 loại hội thoại (1-1, nhóm có AI riêng, chatbot trợ lý)
dùng chung bảng `conversations`, phân biệt bằng `type`.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.enums import ConversationType, MessageSenderRole, MessageType, pg_enum
from src.db.session import Base, CreatedAtMixin, uuid_pk


class Conversation(CreatedAtMixin, Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = uuid_pk()
    type: Mapped[ConversationType] = mapped_column(pg_enum(ConversationType, "conversation_type"), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)  # tên nhóm; NULL với direct/assistant
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # soft delete

    members: Mapped[list["ConversationMember"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", cascade="all, delete-orphan")


class ConversationMember(Base):
    """Phase 1 chưa phân quyền owner/member trong nhóm (để Phase 2)."""

    __tablename__ = "conversation_members"
    __table_args__ = (Index("ix_conversation_members_user_id", "user_id"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    conversation: Mapped["Conversation"] = relationship(back_populates="members")


class Message(CreatedAtMixin, Base):
    """Tin nhắn của người dùng lẫn AI. AI gửi thì `sender_id = NULL`, phân biệt qua `sender_role`."""

    __tablename__ = "messages"
    __table_args__ = (
        # load lịch sử phân trang: mới nhất trước
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
        Index("ux_messages_audio_job_id", "audio_job_id", unique=True),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    sender_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    sender_role: Mapped[MessageSenderRole] = mapped_column(
        pg_enum(MessageSenderRole, "message_sender_role"), nullable=False
    )
    type: Mapped[MessageType] = mapped_column(pg_enum(MessageType, "message_type"), nullable=False)
    # text tin nhắn; với voice = transcript do PhoWhisper sinh
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)  # R2 key, chỉ khi type=voice
    audio_duration_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Voice message dùng chung AudioJob với trang Voice Intelligence: upload một lần,
    # PhoWhisper/tóm tắt/facts chạy cùng pipeline và vẫn truy ngược được đúng hội thoại.
    audio_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("audio_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # soft delete

    conversation: Mapped["Conversation"] = relationship(back_populates="messages")
    summary: Mapped["MessageSummary | None"] = relationship(back_populates="message", cascade="all, delete-orphan")


class MessageSummary(CreatedAtMixin, Base):
    """Tóm tắt riêng 1 tin nhắn khi user yêu cầu (áp dụng cho cả text lẫn voice)."""

    __tablename__ = "message_summaries"

    id: Mapped[uuid.UUID] = uuid_pk()
    message_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)  # LLM (OpenRouter) sinh

    message: Mapped["Message"] = relationship(back_populates="summary")
