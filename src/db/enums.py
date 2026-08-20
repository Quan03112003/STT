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


class FactType(StrEnum):
    """Loại sự kiện AI trích ra từ transcript/tin nhắn (xem ARCHITECTURE §RAG).

    Đây là ENUM thật trong DB vì tập giá trị đã đóng — khác với `source_type`/`claim_type`
    bên dưới, để kiểu `text` có chủ đích cho dễ mở rộng.
    """

    DECISION = "decision"  # đã chốt
    COMMITMENT = "commitment"  # ai đó nhận việc
    OPEN_QUESTION = "open_question"  # còn bỏ ngỏ
    RISK = "risk"  # rủi ro được nêu
    INFO = "info"  # thông tin nền


# ---- Các giá trị đa hình (lưu dạng `text`, KHÔNG phải ENUM) ----
# Cố ý không dùng ENUM: thêm nguồn mới (slide, tài liệu đính kèm ở Phase 2) chỉ là thêm
# một chuỗi, không cần migration đổi kiểu.


class ClaimType(StrEnum):
    """`citations.claim_type` — thứ đang được trích dẫn."""

    SUMMARY_ITEM = "summary_item"
    FACT = "fact"
    CHAT_ANSWER = "chat_answer"
    # PR3 tính năng hợp đồng: trích dẫn của 1 trường đã điền (`filled_document_fields.id`) —
    # SAO CHÉP lại citation của `Fact` nguồn (source_fact_id), không tính lại từ đầu. Cột
    # `claim_type` là String(32) thuần (xem comment ở `Citation` model), nên thêm giá trị
    # mới KHÔNG cần migration — bài học từ chính PR2 (pg_enum thêm value là chuyện khác hẳn).
    TEMPLATE_FIELD = "template_field"


class CitationSourceType(StrEnum):
    """`citations.source_type` — nguồn của trích dẫn."""

    TRANSCRIPT_SEGMENT = "transcript_segment"
    MESSAGE = "message"


class FactSourceType(StrEnum):
    """`facts.source_type` — fact được trích ra từ đâu."""

    AUDIO_JOB = "audio_job"
    MESSAGE = "message"
    MEETING = "meeting"


class DocumentType(StrEnum):
    """`contract_templates.document_type` — loại văn bản mẫu này dùng để sinh ra.

    Quyết định NGUỒN ĐIỀN, không chỉ là nhãn hiển thị:
      * `MINUTES`  -> `MinutesFieldResolver` (Python thuần, đọc facts/persons đã có cấu trúc)
        chạy trước; trường nào nó không nhận ra mới rơi xuống `FieldMapper`.
      * `CONTRACT` -> `FieldMapper` (LLM + đối chiếu verbatim) như PR3, không đổi.

    Lưu dạng `text` chứ không `pg_enum` — cùng lý do đã áp cho `facts.source_type`/
    `citations.claim_type`: thêm loại văn bản mới (tờ trình, quyết định...) chỉ là thêm một
    chuỗi, không phải migration đổi kiểu ENUM (thứ Postgres không cho revert).
    """

    MINUTES = "minutes"
    CONTRACT = "contract"


class ContractTemplateStatus(StrEnum):
    """`contract_templates.status` — xem docs/planning/contract_autofill_plan.md §3.

    Không dùng `pg_enum` (khác `AudioJobStatus`) — chỉ 3 giá trị, không cần Postgres ENUM
    type riêng, cùng quyết định đã áp cho `facts.source_type`/`citations.claim_type`.
    """

    UPLOADED = "uploaded"
    PARSED = "parsed"
    FAILED = "failed"


class TemplateFieldType(StrEnum):
    """`template_fields.field_type` — LLM gợi ý khi `TemplateFieldParser` đặt nhãn, chỉ để
    hiển thị/gợi ý input phù hợp ở FE — KHÔNG ràng buộc giá trị điền vào sau này (PR3).

    `LIST` là ngoại lệ: nó KHÔNG do LLM đoán mà do `TemplateFieldParser` gán tất định khi
    `field_key` nằm trong bộ từ khoá dành riêng của biên bản (xem
    docs/planning/minutes_autofill_plan.md §2.1). Đây là loại DUY NHẤT ảnh hưởng tới cách
    xuất file: `DocumentExporter` bọc giá trị bằng `docxtpl.Listing` để xuống dòng đúng
    trong Word, thay vì đổ thẳng chuỗi có `\\n` (Word sẽ nuốt mất, thành một dòng dài).
    """

    TEXT = "text"
    DATE = "date"
    CURRENCY = "currency"
    NUMBER = "number"
    LIST = "list"


class FieldDetectionSource(StrEnum):
    """Nguồn phát hiện trường trong mẫu — lưu dạng chuỗi có CHECK constraint."""

    JINJA = "jinja"
    HEURISTIC = "heuristic"


def pg_enum(enum_cls: type[Enum], name: str) -> SAEnum:
    """Tạo kiểu cột ENUM cho Postgres, lưu theo `.value` của Enum."""
    return SAEnum(enum_cls, name=name, values_callable=lambda e: [m.value for m in e])
