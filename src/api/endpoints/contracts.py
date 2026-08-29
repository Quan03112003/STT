"""Endpoints domain "hợp đồng" → `/api/v1/contracts` — upload mẫu `.docx`, xem biến đã nhận
diện (PR2), điền tự động + HITL #2 + xuất file (PR3). Xem
docs/planning/contract_autofill_plan.md §4.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, Query, UploadFile, status
from fastapi.responses import Response

from src.api.deps import CurrentUser, DbSession
from src.core.exceptions import BadRequestError
from src.db.enums import DocumentType
from src.models.contract import (
    ContractTemplateResponse,
    CreateFillRequest,
    ExportFilledDocumentRequest,
    FilledDocumentDownloadResponse,
    FilledDocumentFieldResponse,
    FilledDocumentPreviewResponse,
    FilledDocumentResponse,
    UpdateFilledFieldRequest,
)
from src.services.contract_fill_service import ContractFillService
from src.services.contract_template_service import ContractTemplateService
from src.services.minutes_template_builder import MinutesTemplateBuilder

router = APIRouter(prefix="/contracts", tags=["Contracts"])

_DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Mẫu biên bản họp đóng gói theo mã nguồn (không phải dữ liệu người dùng, không nằm ở R2):
# nó phải có mặt kể cả khi kho lưu trữ ngoài chưa cấu hình, và phải cùng phiên bản với code.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_STARTER_MINUTES_DOCX = _REPO_ROOT / "src/assets/templates/bien_ban_hop_chuan.docx"


@router.post(
    "/templates",
    response_model=ContractTemplateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload mẫu hợp đồng/biên bản .docx (Jinja2 {{ten_bien}}) và tự động nhận diện biến",
)
async def create_template(
    db: DbSession,
    user: CurrentUser,
    file: UploadFile = File(..., description="Mẫu .docx dùng cú pháp Jinja2 {{ten_bien}}"),
    title: str | None = Form(
        default=None,
        max_length=255,
        description="Tên hiển thị. Bỏ trống thì backend dùng tên file.",
    ),
    document_type: DocumentType = Form(
        default=DocumentType.MINUTES,
        description=(
            "'minutes' (mặc định) -> điền bằng MinutesFieldResolver (Python thuần). "
            "'contract' -> điền bằng FieldMapper (LLM), hành vi PR3 không đổi."
        ),
    ),
) -> ContractTemplateResponse:
    filename = file.filename or ""
    if not filename:
        raise BadRequestError("Không xác định được tên file")

    file_data = await file.read()
    await file.close()

    service = ContractTemplateService(db)
    return service.tao_moi(
        user.id,
        file_data=file_data,
        filename=filename,
        title=title,
        document_type=document_type,
    )


@router.get(
    "/templates",
    response_model=list[ContractTemplateResponse],
    summary="Danh sách mẫu hợp đồng của tôi",
)
def list_templates(
    db: DbSession,
    user: CurrentUser,
    document_type: DocumentType | None = Query(default=None, description="Lọc theo loại — bỏ trống thì trả cả hai"),
) -> list[ContractTemplateResponse]:
    return ContractTemplateService(db).danh_sach_cua_toi(user.id, document_type=document_type)


@router.get(
    "/templates/starter",
    summary="Tải mẫu biên bản .docx CHUẨN — đã cắm sẵn đúng bộ từ khoá MinutesFieldResolver nhận ra",
)
def download_starter_template(
    document_type: DocumentType = Query(default=DocumentType.MINUTES),
) -> Response:
    """Đặt TRƯỚC `/templates/{template_id}` có chủ đích — nếu đảo thứ tự, FastAPI khớp
    `"starter"` vào path param `template_id: uuid.UUID` trước và trả 422 thay vì chạy route
    này (route được thử theo thứ tự khai báo).

    Chỉ có mẫu chuẩn cho `minutes` ở V1 — hợp đồng không có bộ trường cố định nào để đóng gói
    sẵn (mỗi hợp đồng một cấu trúc khác nhau), nên `document_type=contract` báo lỗi rõ ràng
    thay vì trả nhầm mẫu biên bản.
    """
    if document_type != DocumentType.MINUTES:
        raise BadRequestError(
            "Chỉ có mẫu chuẩn cho biên bản cuộc họp — hợp đồng không có cấu trúc cố định "
            "để đóng gói sẵn, hãy tự soạn mẫu .docx với cú pháp {{ten_bien}}"
        )

    docx_bytes = MinutesTemplateBuilder().tao_mau_chuan()
    return Response(
        content=docx_bytes,
        media_type=_DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": 'attachment; filename="mau_bien_ban_chuan.docx"',
        },
    )


@router.post(
    "/templates/use-starter",
    response_model=ContractTemplateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Dùng thẳng mẫu biên bản dựng sẵn — không bắt người dùng tải về rồi tải lên lại",
)
def use_starter_template(
    db: DbSession,
    user: CurrentUser,
    title: str | None = Form(default=None, max_length=255),
) -> ContractTemplateResponse:
    """Tạo mẫu từ file `.docx` đóng gói sẵn trong repo, đi qua ĐÚNG đường của bản tải lên.

    Vì sao không dùng lại `MinutesTemplateBuilder.tao_mau_chuan()`: bản đó sinh mẫu bằng
    code với cú pháp `{{ten_bien}}`, còn file này là biên bản Word đời thật (chỗ điền là
    dấu chấm lửng) — `MinutesSectionScanner` nhận ra 11 mục trên nó mà không cần LLM.

    Đặt TRƯỚC `/templates/{template_id}` cùng lý do với `/templates/starter`: FastAPI thử
    route theo thứ tự khai báo, để sau thì `"use-starter"` bị khớp vào `template_id: UUID`
    và trả 422.
    """
    duong_dan = _STARTER_MINUTES_DOCX
    if not duong_dan.is_file():
        raise BadRequestError(
            f"Thiếu mẫu biên bản dựng sẵn tại {duong_dan.relative_to(_REPO_ROOT)} — "
            "kiểm tra lại bước đóng gói"
        )

    return ContractTemplateService(db).tao_moi(
        user.id,
        file_data=duong_dan.read_bytes(),
        filename=duong_dan.name,
        title=title or "Biên bản họp (mẫu có sẵn)",
        document_type=DocumentType.MINUTES,
    )


@router.post(
    "/templates/compare",
    summary="Diagnostic: quét một DOCX một lần và so sánh DeepSeek với Qwen V5",
)
async def compare_template_parsers(
    user: CurrentUser,
    file: UploadFile = File(..., description="DOCX chỉ dùng để phân loại; không Fill/ghi DB"),
) -> dict:
    """Compare is read-only and never invokes the downstream FillService."""
    from src.agents.nodes.template_parser import TemplateFieldParser

    filename = file.filename or "template.docx"
    docx_bytes = await file.read()
    await file.close()
    _fields, report = await TemplateFieldParser().phan_tich_compare(docx_bytes, source_file=filename)
    if report is None:
        return {
            "source_file": filename,
            "summary": {"scanner_candidates": 0},
            "candidates": [],
        }
    return {
        "source_file": report.source_file,
        "active_backend": report.active_backend,
        "summary": report.summary,
        "candidates": report.candidates,
    }


@router.get(
    "/templates/{template_id}",
    response_model=ContractTemplateResponse,
    summary="Chi tiết 1 mẫu, kèm các biến đã nhận diện",
)
def get_template(
    db: DbSession,
    user: CurrentUser,
    template_id: uuid.UUID,
) -> ContractTemplateResponse:
    return ContractTemplateService(db).lay_chi_tiet_cua_toi(user.id, template_id)


@router.delete(
    "/templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Xoá mẫu hợp đồng (và file trên R2)",
)
def delete_template(
    db: DbSession,
    user: CurrentUser,
    template_id: uuid.UUID,
) -> None:
    ContractTemplateService(db).xoa(user.id, template_id)


# ---------------------------------------------------------------------------
# PR3 — Điền tự động + HITL #2 + xuất file
# ---------------------------------------------------------------------------


@router.post(
    "/fill",
    response_model=FilledDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Điền tự động 1 mẫu từ facts của audio job hoặc meeting đã tóm tắt xong",
)
def create_fill(
    db: DbSession,
    user: CurrentUser,
    body: CreateFillRequest,
) -> FilledDocumentResponse:
    return ContractFillService(db).tao_moi(
        user.id,
        template_id=body.template_id,
        source_type=body.source_type,
        source_id=body.source_id,
    )


@router.get(
    "/fill/{filled_document_id}",
    response_model=FilledDocumentResponse,
    summary="Trạng thái + toàn bộ trường (value/confidence/needs_review/candidates) — payload chính của màn HITL #2",
)
def get_fill(
    db: DbSession,
    user: CurrentUser,
    filled_document_id: uuid.UUID,
) -> FilledDocumentResponse:
    return ContractFillService(db).lay_chi_tiet_cua_toi(user.id, filled_document_id)


@router.patch(
    "/fill/{filled_document_id}/fields/{field_id}",
    response_model=FilledDocumentFieldResponse,
    summary="Sửa tay HOẶC chọn 1 candidate cho 1 trường (HITL #2)",
)
def update_fill_field(
    db: DbSession,
    user: CurrentUser,
    filled_document_id: uuid.UUID,
    field_id: uuid.UUID,
    body: UpdateFilledFieldRequest,
) -> FilledDocumentFieldResponse:
    return ContractFillService(db).cap_nhat_truong(
        user.id,
        filled_document_id,
        field_id,
        value=body.value,
    )


@router.get(
    "/fill/{filled_document_id}/preview",
    response_model=FilledDocumentPreviewResponse,
    summary="Bản nháp biên bản theo đúng bố cục mẫu — payload cho khung xem trước sửa trực tiếp",
)
def preview_fill(
    db: DbSession,
    user: CurrentUser,
    filled_document_id: uuid.UUID,
) -> FilledDocumentPreviewResponse:
    return ContractFillService(db).xem_truoc(user.id, filled_document_id)


@router.get(
    "/fill/{filled_document_id}/preview.docx",
    summary="File .docx render tại chỗ để xem bản Word thật — KHÔNG upload R2, không đánh dấu đã xuất",
    response_class=Response,
)
def preview_fill_docx(
    db: DbSession,
    user: CurrentUser,
    filled_document_id: uuid.UUID,
) -> Response:
    docx_bytes = ContractFillService(db).xem_truoc_docx(user.id, filled_document_id)
    return Response(
        content=docx_bytes,
        media_type=_DOCX_MEDIA_TYPE,
        # `inline`: trình duyệt fetch về rồi tự render bằng `docx-preview`, không phải tải file.
        headers={"Content-Disposition": 'inline; filename="ban-nhap.docx"'},
    )


@router.get(
    "/fill/{filled_document_id}/preview.pdf",
    summary="Bản in PDF dàn trang thật (LibreOffice/Word) — sát Word nhất, chỉ đọc",
    response_class=Response,
)
def preview_fill_pdf(
    db: DbSession,
    user: CurrentUser,
    filled_document_id: uuid.UUID,
) -> Response:
    pdf_bytes = ContractFillService(db).xem_truoc_pdf(user.id, filled_document_id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="ban-nhap.pdf"'},
    )


@router.post(
    "/fill/{filled_document_id}/export",
    response_model=FilledDocumentDownloadResponse,
    summary="Render .docx, upload R2, trả URL tải về",
)
def export_fill(
    db: DbSession,
    user: CurrentUser,
    filled_document_id: uuid.UUID,
    body: ExportFilledDocumentRequest,
) -> FilledDocumentDownloadResponse:
    return ContractFillService(db).xuat_ban(
        user.id,
        filled_document_id,
        allow_draft=body.allow_draft,
    )


@router.get(
    "/fill/{filled_document_id}/download",
    response_model=FilledDocumentDownloadResponse,
    summary="URL tải file đã xuất — mirror GET /voice/jobs/{id}/audio-url",
)
def download_fill(
    db: DbSession,
    user: CurrentUser,
    filled_document_id: uuid.UUID,
) -> FilledDocumentDownloadResponse:
    return ContractFillService(db).lay_url_tai_ve(user.id, filled_document_id)
