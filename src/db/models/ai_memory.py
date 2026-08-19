"""Bộ nhớ AI — `summary_items`, `citations`, `facts`, `user_profiles`.

Xem `docs/architecture/06-luu-tru-va-schema.md` và `09-so-do-database.md`.

Bốn bảng này là phần AI đọc/ghi, tách khỏi dữ liệu nghiệp vụ thuần (tin nhắn, audio job):

- `summary_items` — từng ý trong bản tóm tắt (`audio_jobs.summary_text` chỉ giữ đoạn mở đầu)
- `citations`    — nối mỗi ý/fact về đúng đoạn transcript hoặc tin nhắn gốc
- `facts`        — bộ nhớ dạng sự kiện, nền của RAG (embed cái này, KHÔNG embed text thô)
- `user_profiles`— hồ sơ cá nhân hoá, dùng ở bước Personalizer (làm sau)

QUY ƯỚC ĐA HÌNH: `claim_id` / `source_id` KHÔNG có FK cứng vì trỏ tới nhiều bảng khác nhau.
Ràng buộc toàn vẹn phải kiểm ở tầng service. Đổi lại, thêm loại nguồn mới (slide ở Phase 2)
không cần migration.
"""

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.enums import FactType, pg_enum
from src.db.session import Base, CreatedAtMixin, uuid_pk

# Số chiều của model embedding tiếng Việt (BGE-M3 / Vietnamese_Embedding).
# Đổi model có số chiều khác => phải migration lại cột + dựng lại index.
EMBEDDING_DIM = 1024

# Kiểu chỉ có trên Postgres — cho chạy được cả SQLite khi test cục bộ.
_Vector = Vector(EMBEDDING_DIM).with_variant(Text(), "sqlite")
_TSVector = TSVECTOR().with_variant(Text(), "sqlite")
_TextArray = ARRAY(Text()).with_variant(Text(), "sqlite")


class SummaryItem(CreatedAtMixin, Base):
    """Một ý trong bản tóm tắt cuộc họp, gắn trích dẫn riêng qua `citations`."""

    __tablename__ = "summary_items"
    __table_args__ = (
        Index("ix_summary_items_job_order", "job_id", "order_index"),
        Index("ix_summary_items_meeting_order", "meeting_id", "order_index"),
        CheckConstraint(
            "(job_id IS NOT NULL) <> (meeting_id IS NOT NULL)",
            name="ck_summary_items_one_source",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("audio_jobs.id", ondelete="CASCADE"), nullable=True
    )
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=True
    )
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    topic: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Critic hạ điểm khi bằng chứng yếu; < 1.0 thì FE gắn nhãn "AI suy luận"
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1.0")

    job: Mapped["AudioJob | None"] = relationship(back_populates="summary_items")  # noqa: F821
    meeting: Mapped["Meeting | None"] = relationship(back_populates="summary_items")  # noqa: F821


class Citation(CreatedAtMixin, Base):
    """Nối một câu AI nói ra về đúng chỗ nó lấy ra.

    Dùng chung cho cả 2 cấp trích dẫn: cấp 1 hiển thị `quote`, cấp 2 dùng `start_ms`/`end_ms`
    để phát lại đúng đoạn audio gốc.
    """

    __tablename__ = "citations"
    __table_args__ = (
        Index("ix_citations_claim", "claim_type", "claim_id"),  # lấy trích dẫn của 1 ý tóm tắt
        Index("ix_citations_source", "source_type", "source_id"),  # tra ngược: đoạn này bị trích ở đâu
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    # Thứ được trích dẫn — xem enums.ClaimType (lưu `text`, không ENUM)
    claim_type: Mapped[str] = mapped_column(String(32), nullable=False)
    claim_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    # Nguồn — xem enums.CitationSourceType
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)  # nguyên văn câu gốc
    # NULL khi nguồn là tin nhắn text (không có mốc thời gian để nghe lại)
    start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Fact(CreatedAtMixin, Base):
    """Bộ nhớ dạng sự kiện — mỗi bản ghi là 1 ý trọn vẹn, tự đứng được khi tách ngữ cảnh.

    RAG truy hồi trên bảng này (KHÔNG chunk transcript rồi embed): hội thoại nhiều người mà
    cắt theo số từ thì mỗi chunk lẫn nhiều người, nhiều chủ đề — truy hồi rất nhiễu.
    """

    __tablename__ = "facts"
    __table_args__ = (
        Index("ix_facts_conversation_created", "conversation_id", "created_at"),
        Index("ix_facts_owner_due", "owner_user_id", "due_date"),  # cho Personalizer
        Index("ix_facts_source", "source_type", "source_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    type: Mapped[FactType] = mapped_column(pg_enum(FactType, "fact_type"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Người chịu trách nhiệm; NULL khi chưa map được tên trong transcript sang user hệ thống
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1.0")

    # Human-in-the-loop: bật khi Fact Extractor tự suy diễn một giá trị (vd due_date từ
    # "quý hai năm 2027") mà không có bằng chứng trực tiếp — xem `date_grounding.py` và
    # docs/architecture/18 §1.6. Fact vẫn được lưu và vẫn hiện giá trị suy diễn làm gợi ý,
    # nhưng bị CHẶN KHỎI RAG (xem retrieval.py::dieu_kien_acl và _hybrid_postgres) tới khi
    # người dùng duyệt qua `PATCH /facts/{id}`.
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Tên các trường đang bị nghi ngờ, vd ["due_date"] — để UI biết ô nào cần bôi đỏ/nghe lại
    # audio gốc (qua citations.start_ms/end_ms) thay vì bắt người dùng đoán cả fact sai ở đâu.
    review_fields: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")

    # Nguồn (đa hình) — xem enums.FactSourceType
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)

    # Phạm vi quyền xem. LỌC CỘT NÀY TRONG SQL, không lọc sau khi lấy kết quả —
    # nếu không sẽ rò rỉ nội dung giữa các nhóm chat.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True
    )

    # NULL được: hệ thống chạy bằng full-text thuần trong lúc chưa dựng embedding worker
    embedding: Mapped[list[float] | None] = mapped_column(_Vector, nullable=True)
    # Điền bằng trigger `to_tsvector('simple', unaccent(content))` — dựng ở bước RAG full-text
    tsv: Mapped[str | None] = mapped_column(_TSVector, nullable=True)


class UserProfile(Base):
    """Hồ sơ để cá nhân hoá bản tóm tắt (bước Personalizer — làm sau)."""

    __tablename__ = "user_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role_note: Mapped[str | None] = mapped_column(Text, nullable=True)  # vd "phụ trách STT"
    interests: Mapped[list[str] | None] = mapped_column(_TextArray, nullable=True)
    tone: Mapped[str | None] = mapped_column(String(32), nullable=True)  # "ngắn gọn" | "chi tiết"
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
