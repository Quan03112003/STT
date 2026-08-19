"""Module Hợp đồng/biên bản tự động điền — `contract_templates`, `template_fields`,
`filled_documents`, `filled_document_fields`, `filled_document_field_candidates`.

Xem docs/planning/contract_autofill_plan.md §0/§3.

QUYẾT ĐỊNH CÓ CHỦ ĐÍCH (khác `ContractTemplate.status`/`TemplateField.field_type` ở trên,
vốn dùng `pg_enum`): `FilledDocument.status`/`.source_type` dưới đây dùng `String` THUẦN,
KHÔNG `pg_enum` — đúng quy ước `Fact.source_type`/`Citation.claim_type` đã có sẵn (xem comment
ở `ai_memory.py`: "lưu text, không ENUM"). Lý do thực tế: PR2 đã tốn 2 lần vỡ migration thật
trên Neon (`DuplicateObject` khi `CREATE TYPE` chạy 2 lần do `op.create_table()` tự tạo type
ENUM gắn trong cột — xem migration `a1b2c3d4e5f6`). Với các cột thêm SAU migration đầu (khác
`ContractTemplateStatus` được tạo NGAY KHI bảng ra đời), tránh hẳn `pg_enum` là cách rẻ nhất để
không lặp lại lớp lỗi đó — validate giá trị hợp lệ ở tầng Pydantic/service, không ở DB.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.enums import (
    ContractTemplateStatus,
    DocumentType,
    FieldDetectionSource,
    TemplateFieldType,
    pg_enum,
)
from src.db.session import Base, CreatedAtMixin, uuid_pk


class ContractTemplate(CreatedAtMixin, Base):
    """1 mẫu `.docx` người dùng upload — TÁI DÙNG nhiều lần cho nhiều lần "điền tự động"
    (khác `AudioJob`: 1 job = 1 lần chạy; mẫu không gắn 1-1 với 1 file audio, xem
    docs/planning/contract_autofill_plan.md §2.1)."""

    __tablename__ = "contract_templates"
    __table_args__ = (Index("ix_contract_templates_user_created", "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)

    # 'minutes' | 'contract' — xem `enums.DocumentType`. Quyết định NGUỒN ĐIỀN ở
    # `fill_document_job`, không chỉ là nhãn hiển thị. `String` thuần chứ không `pg_enum`,
    # đúng lý do ghi ở docstring đầu file (cột thêm SAU migration tạo bảng).
    # server_default='contract': mẫu đã upload trước tính năng biên bản vẫn chạy y như cũ.
    document_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DocumentType.MINUTES.value, server_default="contract"
    )

    # R2: templates/{user_id}/{template_id}/source.docx — Postgres chỉ giữ KHOÁ, không giữ
    # URL (đúng quy ước `audio_jobs.source_object_key`, xem docs/architecture 06 §1).
    storage_object_key: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[ContractTemplateStatus] = mapped_column(
        pg_enum(ContractTemplateStatus, "contract_template_status"),
        nullable=False,
        default=ContractTemplateStatus.UPLOADED,
    )

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    fields: Mapped[list["TemplateField"]] = relationship(
        back_populates="template",
        cascade="all, delete-orphan",
        order_by="TemplateField.order_index",
    )


class TemplateField(Base):
    """Một trường nhận diện trong mẫu, kèm nguồn Jinja chính xác hoặc heuristic cần duyệt."""

    __tablename__ = "template_fields"
    __table_args__ = (
        UniqueConstraint("template_id", "field_key", name="uq_template_fields_key"),
        CheckConstraint(
            "detected_by IN ('jinja', 'heuristic')",
            name="ck_template_fields_detected_by",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()

    template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contract_templates.id", ondelete="CASCADE"), nullable=False
    )

    # Đúng tên biến trong docx (`docxtpl` liệt kê) — KHÔNG được LLM viết lại, chỉ dùng để
    # render khi điền giá trị (PR3): `template.render({field_key: gia_tri})`.
    field_key: Mapped[str] = mapped_column(String(255), nullable=False)

    # LLM gợi ý nhãn dễ đọc từ `field_key` thô (vd "ten_ben_a" -> "Tên bên A") — chỉ để hiển
    # thị, sai ở đây chỉ làm nhãn xấu chứ không làm sai cấu trúc dữ liệu.
    label: Mapped[str] = mapped_column(String(255), nullable=False)

    field_type: Mapped[TemplateFieldType] = mapped_column(
        pg_enum(TemplateFieldType, "template_field_type"),
        nullable=False,
        default=TemplateFieldType.TEXT,
    )

    detected_by: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=FieldDetectionSource.JINJA.value,
        server_default=FieldDetectionSource.JINJA.value,
    )

    vai_goi_y: Mapped[str | None] = mapped_column(String(40), nullable=True)

    order_index: Mapped[int] = mapped_column(Integer, nullable=False)

    template: Mapped["ContractTemplate"] = relationship(back_populates="fields")


class FilledDocument(CreatedAtMixin, Base):
    """1 lần "điền tự động" — 1 mẫu + 1 nguồn `audio_job` hoặc `meeting` đã có facts.

    Validate loại nguồn ở `CreateFillRequest`/`ContractFillService`, không dùng CHECK
    constraint DB để giữ quy ước source đa hình có thể mở rộng.
    """

    __tablename__ = "filled_documents"
    __table_args__ = (Index("ix_filled_documents_user_created", "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()

    template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contract_templates.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    # 'audio_job' | 'meeting' — String thuần, xem lý do ở đầu file.
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)

    # processing -> ready (FieldMapper xong) -> exported | failed
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="processing", server_default="processing"
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    exported_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    exported_format: Mapped[str | None] = mapped_column(String(10), nullable=True)
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    fields: Mapped[list["FilledDocumentField"]] = relationship(
        back_populates="filled_document", cascade="all, delete-orphan"
    )


class FilledDocumentField(Base):
    """Giá trị HIỆN TẠI của 1 trường trong 1 `FilledDocument` — sửa thì UPDATE tại chỗ, không
    versioning (giống `facts`: sửa tại chỗ, không giữ lịch sử — xem plan §7 "việc chưa làm")."""

    __tablename__ = "filled_document_fields"
    __table_args__ = (
        UniqueConstraint(
            "filled_document_id", "template_field_id", name="uq_filled_document_fields_field"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()

    filled_document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("filled_documents.id", ondelete="CASCADE"), nullable=False
    )
    template_field_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("template_fields.id", ondelete="CASCADE"), nullable=False
    )

    # NULL = FieldMapper không tìm được giá trị nào có bằng chứng verbatim trong transcript —
    # ĐÂY LÀ KẾT QUẢ ĐÚNG, không phải lỗi (xem `_kiem_tra_verbatim`, plan §5.3).
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0.0")
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    edited_by_user: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    # Truy vết — fact nào (nếu có) là nguồn của `value` hiện tại. Không FK cứng: `facts` có
    # thể bị xoá độc lập (cùng lý do `citations.claim_id`/`source_id` không FK cứng), và giá
    # trị field vẫn phải đọc được dù fact gốc không còn.
    source_fact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    filled_document: Mapped["FilledDocument"] = relationship(back_populates="fields")
    template_field: Mapped["TemplateField"] = relationship()
    candidates: Mapped[list["FilledDocumentFieldCandidate"]] = relationship(
        back_populates="field",
        cascade="all, delete-orphan",
        order_by="FilledDocumentFieldCandidate.rank",
    )


class FilledDocumentFieldCandidate(Base):
    """Top-K ứng viên đã tính sẵn cho 1 trường — FE render dropdown thẳng từ đây.

    `plausibility` KHÔNG PHẢI cosine similarity (khác `PersonCandidate.similarity` của
    voiceprint — vector 512-d thật, phép đo hình học). Đây là ước lượng CHỦ QUAN của LLM khi
    trích xuất, cố ý đặt tên field khác `similarity` để không ai nhầm là cùng loại đại lượng —
    xem docs/planning/contract_autofill_plan.md §5.3 (bảng so sánh 2 khái niệm).
    """

    __tablename__ = "filled_document_field_candidates"
    __table_args__ = (
        UniqueConstraint(
            "filled_document_field_id", "rank", name="uq_filled_document_field_candidates_rank"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()

    filled_document_field_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("filled_document_fields.id", ondelete="CASCADE"), nullable=False
    )
    candidate_value: Mapped[str] = mapped_column(Text, nullable=False)
    plausibility: Mapped[float] = mapped_column(Float, nullable=False)
    source_fact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)  # 1..5

    field: Mapped["FilledDocumentField"] = relationship(back_populates="candidates")
