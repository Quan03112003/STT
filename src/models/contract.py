"""Schema (DTO) domain "hợp đồng" — mẫu `.docx` + biến đã nhận diện (PR2) + điền giá trị/
HITL #2/xuất file (PR3). Xem docs/planning/contract_autofill_plan.md §3/§4.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.db.enums import (
    ContractTemplateStatus,
    DocumentType,
    FieldDetectionSource,
    TemplateFieldType,
)
from src.models.voice import CitationItem


class TemplateFieldResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    field_key: str = Field(..., description="Đúng tên biến Jinja2 trong mẫu, vd 'ten_ben_a'")
    label: str = Field(..., description="Nhãn tiếng Việt LLM gợi ý, để hiển thị")
    field_type: TemplateFieldType
    detected_by: FieldDetectionSource
    vai_goi_y: str | None = None
    order_index: int


class ContractTemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    original_filename: str
    document_type: DocumentType = Field(
        ...,
        description=(
            "'minutes' -> MinutesFieldResolver (Python thuần) điền trước, phần còn lại mới "
            "qua FieldMapper. 'contract' -> FieldMapper (LLM) như PR3, không đổi."
        ),
    )
    status: ContractTemplateStatus = Field(
        ...,
        description="uploaded (vừa tải lên) -> parsed (đã nhận diện xong biến) | failed",
    )
    error_message: str | None = Field(
        default=None,
        description="Lý do parse thất bại — chỉ có giá trị khi status=failed",
    )
    created_at: datetime

    fields: list[TemplateFieldResponse] = Field(
        default_factory=list,
        description=(
            "Danh sách biến đã nhận diện — RỖNG ở GET /templates (list nhẹ, không JOIN), "
            "có giá trị ở GET /templates/{id} sau khi status=parsed."
        ),
    )


# ---------------------------------------------------------------------------
# PR3 — Điền giá trị (FieldMapper) + HITL #2 + xuất file
# ---------------------------------------------------------------------------


class CreateFillRequest(BaseModel):
    """Body `POST /contracts/fill`."""

    template_id: uuid.UUID
    source_type: Literal["audio_job", "meeting"] = Field(
        ...,
        description=(
            "Nguồn facts dùng để điền: file ghi âm đã tóm tắt ('audio_job') hoặc cuộc họp "
            "trực tuyến đã tóm tắt ('meeting')."
        ),
    )
    source_id: uuid.UUID = Field(
        ..., description="ID audio_job hoặc meeting đã tóm tắt xong (có facts)"
    )


class FieldCandidateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    candidate_value: str
    plausibility: float = Field(
        ...,
        description="Ước lượng chủ quan của LLM khi trích xuất — KHÔNG PHẢI cosine similarity",
    )
    source_fact_id: uuid.UUID | None = None
    rank: int


class FilledDocumentFieldResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    template_field_id: uuid.UUID
    field_key: str
    label: str
    field_type: TemplateFieldType
    detected_by: FieldDetectionSource
    vai_goi_y: str | None = None
    co_vai: bool
    value: str | None = Field(
        default=None,
        description="NULL = chưa tìm được giá trị nào có bằng chứng verbatim — bình thường",
    )
    confidence: float
    needs_review: bool
    edited_by_user: bool
    source_fact_id: uuid.UUID | None = None
    candidates: list[FieldCandidateResponse] = Field(default_factory=list)
    citations: list[CitationItem] = Field(
        default_factory=list,
        description="Sao chép từ citation của source_fact_id — để bấm 'Nghe lại đoạn gốc'",
    )


class FilledDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    template_id: uuid.UUID
    source_type: str
    source_id: uuid.UUID
    status: str = Field(..., description="processing -> ready | exported | failed")
    error_message: str | None = None
    exported_format: str | None = None
    exported_at: datetime | None = None
    created_at: datetime

    fields: list[FilledDocumentFieldResponse] = Field(default_factory=list)


class UpdateFilledFieldRequest(BaseModel):
    """Body `PATCH /contracts/fill/{id}/fields/{field_id}`.

    Sửa tay HOẶC chọn 1 candidate (FE gửi lại `value` của candidate đó) — cùng endpoint,
    mirror hệt `PATCH /facts/{id}` (`FactUpdateRequest`).
    """

    value: str = Field(..., min_length=1, max_length=5000)
    needs_review: Literal[False] = Field(
        default=False,
        description="Luôn False — gửi giá trị khác sẽ bị từ chối. Endpoint này chỉ dùng để xác nhận.",
    )


class ExportFilledDocumentRequest(BaseModel):
    format: Literal["docx"] = Field(
        default="docx",
        description="Chỉ .docx ở V1 — PDF cần LibreOffice, để V2 (plan §0)",
    )
    allow_draft: bool = Field(
        default=False,
        description=(
            "False (mặc định) -> 409 nếu còn trường needs_review=true. True -> vẫn xuất, "
            "đóng dấu 'BẢN NHÁP — DRAFT', trường chưa điền hiện '[CẦN ĐIỀN]' thay vì để trống "
            "trơn (plan §2.4)."
        ),
    )


class FilledDocumentDownloadResponse(BaseModel):
    url: str = Field(..., description="URL tạm thời để tải file đã xuất")
    expires_in: int
