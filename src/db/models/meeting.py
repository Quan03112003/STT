"""Module Meeting — `meetings`, `meeting_participants`, `meeting_notes`, `meeting_messages`."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.enums import MeetingStatus, pg_enum
from src.db.session import Base, CreatedAtMixin, uuid_pk


class Meeting(CreatedAtMixin, Base):
    __tablename__ = "meetings"

    id: Mapped[uuid.UUID] = uuid_pk()
    host_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    room_name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    mode: Mapped[str] = mapped_column(
        "meeting_mode", String(16), nullable=False, default="online", server_default="online"
    )

    status: Mapped[MeetingStatus] = mapped_column(
        pg_enum(MeetingStatus, "meeting_status"), nullable=False, default=MeetingStatus.SCHEDULED
    )
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)

    recording_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    rq_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    progress_stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    progress_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overview: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    participants: Mapped[list["MeetingParticipant"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    notes: Mapped[list["MeetingNote"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")
    messages: Mapped[list["MeetingMessage"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="MeetingMessage.created_at"
    )
    summary_items: Mapped[list["SummaryItem"]] = relationship(  # noqa: F821
        back_populates="meeting", cascade="all, delete-orphan"
    )


class MeetingParticipant(Base):
    __tablename__ = "meeting_participants"

    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("meetings.id", ondelete="CASCADE"), primary_key=True)
    # Production schema legacy dùng `persons` làm danh tính participant. `user_id`
    # vẫn được lưu để các API Meeting hiện tại làm việc trực tiếp với tài khoản đăng nhập.
    # Không khai báo ForeignKey ORM vì `persons` là bảng legacy ngoài metadata
    # hiện tại; PostgreSQL vẫn tự thực thi FK `meeting_participants.person_id`.
    person_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # server_default phải khớp migration b2c8e4f91a03, nếu không `alembic check` báo lệch mãi
    is_muted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_camera_off: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    meeting: Mapped["Meeting"] = relationship(back_populates="participants")


class MeetingInvite(CreatedAtMixin, Base):
    """Lời mời trong ứng dụng, hiển thị tại chuông của tài khoản nhận."""

    __tablename__ = "meeting_invites"
    __table_args__ = (
        UniqueConstraint("meeting_id", "email", name="uq_meeting_invites_meeting_email"),
        Index("ix_meeting_invites_email_created", "email", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("persons.id", ondelete="SET NULL"), nullable=True
    )


class MeetingNote(CreatedAtMixin, Base):
    """Mảnh note AI sinh NGAY TRONG LÚC họp (real-time), xếp theo dòng thời gian."""

    __tablename__ = "meeting_notes"
    __table_args__ = (Index("ix_meeting_notes_meeting_created", "meeting_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    meeting: Mapped["Meeting"] = relationship(back_populates="notes")


class MeetingMessage(CreatedAtMixin, Base):
    """Tin nhắn chat trong phòng họp — lưu lịch sử theo từng cuộc họp."""

    __tablename__ = "meeting_messages"
    __table_args__ = (Index("ix_meeting_messages_meeting_created", "meeting_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False)
    sender_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    meeting: Mapped["Meeting"] = relationship(back_populates="messages")
