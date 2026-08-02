"""Các Enum dùng chung cho ORM model (xem `database.md` §7).

Mỗi Enum Python tương ứng 1 PostgreSQL ENUM type. Dùng `pg_enum()` để khai báo cột
sao cho DB lưu **giá trị** (`"admin"`) chứ không phải tên member (`"ADMIN"`).
"""

from enum import Enum, StrEnum

from sqlalchemy import Enum as SAEnum


class UserRole(StrEnum):
    """Phân quyền cấp hệ thống (Phase 1 chưa có role trong từng nhóm chat)."""

    ADMIN = "admin"
    USER = "user"


class OAuthProvider(StrEnum):
    """Phase 1 chỉ hỗ trợ Google."""

    GOOGLE = "google"


class ConversationType(StrEnum):
    """`assistant` = chatbot bên phải màn hình (1 user + AI, độc lập với AI của nhóm)."""

    DIRECT = "direct"
    GROUP = "group"
    ASSISTANT = "assistant"


class MessageSenderRole(StrEnum):
    """Ai gửi tin nhắn; AI gửi thì `messages.sender_id = NULL`."""

    USER = "user"
    GROUP_AI = "group_ai"
    ASSISTANT_AI = "assistant_ai"


class MessageType(StrEnum):
    TEXT = "text"
    VOICE = "voice"


class AudioJobStatus(StrEnum):
    """`pending` → `processing` → `done` / `error`."""

    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    ERROR = "error"


class PlanStatus(StrEnum):
    """AI đề xuất ở `draft`, user duyệt/sửa rồi mới `approved`."""

    DRAFT = "draft"
    APPROVED = "approved"


class PlanSourceType(StrEnum):
    """Nguồn dữ liệu AI dựa vào để đề xuất kế hoạch (đa hình)."""

    AUDIO_JOB = "audio_job"
    MESSAGE = "message"


class MeetingStatus(StrEnum):
    SCHEDULED = "scheduled"
    LIVE = "live"
    ENDED = "ended"


class UsageKind(StrEnum):
    """Loại chi phí ghi vào `usage_logs`."""

    STT = "stt"
    LLM = "llm"


def pg_enum(enum_cls: type[Enum], name: str) -> SAEnum:
    """Tạo kiểu cột ENUM cho Postgres, lưu theo `.value` của Enum."""
    return SAEnum(enum_cls, name=name, values_callable=lambda e: [m.value for m in e])
