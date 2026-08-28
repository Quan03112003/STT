"""Upload mẫu hợp đồng/biên bản `.docx` + CRUD — xem docs/planning/contract_autofill_plan.md
§0/§3/§4. PR2: chỉ Template + Parser, chưa có Field Mapper/HITL #2/xuất file (PR3).

Theo quy ước tầng service (xem `src/services/fact_service.py`): không import `fastapi`,
raise `AppError` cho lỗi nghiệp vụ, nhận `Session` từ ngoài truyền vào.
"""

from __future__ import annotations

import asyncio
import re
import uuid
import zipfile
from io import BytesIO
from pathlib import Path

from redis.exceptions import RedisError
from rq import Retry
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import BadRequestError, ExternalServiceError, NotFoundError
from src.core.logging import get_logger
from src.db.enums import ContractTemplateStatus, DocumentType
from src.db.models import ContractTemplate, TemplateField
from src.db.session import SessionLocal
from src.models.contract import ContractTemplateResponse
from src.queue import get_queue
from src.services.agent_telemetry_service import agent_user_context
from src.services.doc_to_docx import chuyen_doc_sang_docx, la_doc_doi_cu
from src.services.storage_service import StorageError, get_storage_service

logger = get_logger(__name__)

ALLOWED_EXTENSIONS = {".docx"}
ALLOWED_CONTENT_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
# Mẫu hợp đồng là văn bản — 20MB đã rất rộng rãi, không cần ngưỡng lớn như audio (100MB).
MAX_FILE_SIZE = 20 * 1024 * 1024

_WML_MAIN = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
_DOTX_MAIN = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml"
)
_RE_KY_TU_LA = re.compile(r"[^\w\-]+", re.UNICODE)


def _loai_file_thuc_te(data: bytes) -> str:
    """Đọc duy nhất `[Content_Types].xml` để nhận diện loại OOXML thực tế."""
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            content_types = archive.read("[Content_Types].xml").decode(
                "utf-8", "ignore"
            )
    except (zipfile.BadZipFile, KeyError):
        return "khong_phai_ooxml"

    if _WML_MAIN in content_types:
        return "docx"
    if _DOTX_MAIN in content_types:
        return "dotx"
    return "ooxml_khac"


class ContractTemplateService:
    """Một instance ứng với một `Session` — tạo mới cho mỗi request, giống pattern
    `FactReviewService`/`Session`-per-request của tầng API (`DbSession` trong `api/deps.py`).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def tao_moi(
        self,
        user_id: uuid.UUID,
        *,
        file_data: bytes,
        filename: str,
        title: str | None,
        document_type: DocumentType = DocumentType.MINUTES,
    ) -> ContractTemplateResponse:
        """Upload `.docx` lên R2, tạo record `status=uploaded`, enqueue `parse_template_job`.

        Upload + enqueue trong CÙNG một request (khác `voice_service.create_audio_job`, nơi
        tạo job và enqueue STT là hai bước tách rời) — mẫu hợp đồng không cần bước "xem trước
        rồi mới quyết định xử lý" như audio dài, nên gộp lại cho gọn.

        `document_type` mặc định `MINUTES` (không phải `CONTRACT`): biên bản là trọng tâm hiện
        tại — xem docs/planning/minutes_autofill_plan.md. Endpoint vẫn cho FE truyền tay
        `contract` khi cần, hành vi cũ giữ nguyên 100% cho loại đó.
        """
        # Giữ tên NGƯỜI DÙNG đã tải lên cho `original_filename`: sau khi chuyển `.doc` thì
        # `filename` mang đuôi `.docx`, hiện tên đó lên giao diện thì họ không nhận ra file
        # mình vừa chọn.
        ten_nguoi_dung_tai_len = filename
        file_data, filename = self._chuyen_doc_neu_can(file_data, filename)
        self._kiem_tra_file(file_data, filename)

        template_id = uuid.uuid4()
        ten_file_an_toan = self._lam_sach_ten_file(filename)
        object_key = f"templates/{user_id}/{template_id}/{ten_file_an_toan}"

        normalized_title = (
            title.strip()
            if title and title.strip()
            else Path(filename).stem.strip()[:255] or "Mẫu hợp đồng"
        )

        storage = get_storage_service()
        uploaded = False
        try:
            storage.upload_file(
                file_obj=BytesIO(file_data),
                object_key=object_key,
                content_type=(
                    "application/vnd.openxmlformats-officedocument"
                    ".wordprocessingml.document"
                ),
            )
            uploaded = True

            template = ContractTemplate(
                id=template_id,
                user_id=user_id,
                title=normalized_title,
                original_filename=ten_nguoi_dung_tai_len,
                storage_object_key=object_key,
                status=ContractTemplateStatus.UPLOADED,
                document_type=document_type.value,
            )
            self._db.add(template)
            self._db.commit()
            self._db.refresh(template)
        except StorageError as exc:
            self._db.rollback()
            raise ExternalServiceError("Không thể upload mẫu lên Cloudflare R2") from exc
        except Exception:
            self._db.rollback()
            if uploaded:
                try:
                    storage.delete_file(object_key)
                except StorageError:
                    logger.exception(
                        "Không thể xoá file R2 sau khi lưu contract_templates thất bại: %s",
                        object_key,
                    )
            raise

        self._enqueue_parse(template)
        self._db.refresh(template)
        return self._to_response(template, kem_fields=False)

    def _enqueue_parse(self, template: ContractTemplate) -> None:
        """Enqueue THẤT BẠI (Redis chưa sẵn) -> báo lỗi ngay trong request này, không để
        record kẹt mãi ở `uploaded` mà không ai biết cần thử lại. Khác `_dat_vao_hang_doi`
        (voice.py): ở đó enqueue là request RIÊNG (`POST .../transcribe`), lỗi thì user bấm
        lại được ngay; ở đây enqueue nằm CHUNG request với upload, nên xử lý ngay tại chỗ."""
        settings = get_settings()
        try:
            get_queue().enqueue(
                parse_template_job,
                template.id,
                retry=Retry(max=settings.rq_max_retry, interval=[30, 120]),
            )
        except RedisError as exc:
            template.status = ContractTemplateStatus.FAILED
            template.error_message = "Hàng đợi xử lý chưa sẵn sàng — thử upload lại"
            self._db.commit()
            raise ExternalServiceError(
                "Hàng đợi xử lý chưa sẵn sàng. Khởi động Redis bằng "
                "`docker compose up -d redis` rồi thử lại."
            ) from exc

    def danh_sach_cua_toi(
        self, user_id: uuid.UUID, *, document_type: DocumentType | None = None
    ) -> list[ContractTemplateResponse]:
        """List NHẸ — không JOIN `template_fields`, đúng docstring `ContractTemplateResponse.fields`.

        `document_type=None` (mặc định) trả cả hai loại — FE trang quản lý mẫu tự lọc theo tab
        nếu cần; lọc tại query chỉ khi FE thật sự chỉ cần một loại (vd màn upload nhanh)."""
        cau_truy_van = select(ContractTemplate).where(ContractTemplate.user_id == user_id)
        if document_type is not None:
            cau_truy_van = cau_truy_van.where(
                ContractTemplate.document_type == document_type.value
            )
        rows = self._db.scalars(
            cau_truy_van.order_by(ContractTemplate.created_at.desc())
        ).all()
        return [self._to_response(t, kem_fields=False) for t in rows]

    def lay_chi_tiet_cua_toi(
        self, user_id: uuid.UUID, template_id: uuid.UUID
    ) -> ContractTemplateResponse:
        template = self._lay_template_cua_toi(user_id, template_id)
        return self._to_response(template, kem_fields=True)

    def xoa(self, user_id: uuid.UUID, template_id: uuid.UUID) -> None:
        template = self._lay_template_cua_toi(user_id, template_id)
        try:
            get_storage_service().delete_file(template.storage_object_key)
        except StorageError:
            logger.exception(
                "Không xoá được file R2 khi xoá contract_template %s — vẫn xoá DB",
                template_id,
            )
        self._db.delete(template)
        self._db.commit()

    def _lay_template_cua_toi(
        self, user_id: uuid.UUID, template_id: uuid.UUID
    ) -> ContractTemplate:
        """404 (không phải 403) khi mẫu thuộc người khác — cùng lý do
        `voice_service._lay_job_cua_toi`: 403 lộ việc ID đó CÓ TỒN TẠI, 404 thì không."""
        template = self._db.get(ContractTemplate, template_id)
        if template is None or template.user_id != user_id:
            raise NotFoundError("Không tìm thấy mẫu hợp đồng")
        return template

    @staticmethod
    def _chuyen_doc_neu_can(file_data: bytes, filename: str) -> tuple[bytes, str]:
        """`.doc` đời cũ -> `.docx`, trả về (bytes, tên file) đã chuyển. Loại khác giữ nguyên.

        Chạy TRƯỚC `_kiem_tra_file` chứ không nới lỏng hàm đó: mọi bước sau (upload R2 với
        content-type `.docx`, quét mẫu, chèn biến Jinja, render) đều giả định OOXML. Nới lỏng
        kiểm tra thì `.doc` lọt xuống tận `python-docx` rồi mới vỡ, với thông báo khó hiểu.

        Đổi luôn đuôi tên vì `_lam_sach_ten_file` dùng nó đặt object key trên R2 — để `.doc`
        thì trên R2 có file mang đuôi `.doc` nhưng ruột là `.docx`, đúng cái bẫy khiến Word
        báo "File này không phải văn bản Word". `original_filename` vẫn giữ tên gốc người dùng
        tải lên, xem `tao_moi`.
        """
        if not la_doc_doi_cu(file_data):
            return file_data, filename

        logger.info("Nhận .doc đời cũ (%s) — chuyển sang .docx", filename)
        da_chuyen = chuyen_doc_sang_docx(file_data)
        if da_chuyen is None:
            raise BadRequestError(
                "Đây là file Word đời cũ (.doc) và máy chủ chưa chuyển đổi được. "
                "Mở bằng Word rồi 'Lưu thành' định dạng Word Document (.docx)."
            )
        return da_chuyen, f"{Path(filename).stem}.docx"

    def _kiem_tra_file(self, file_data: bytes, filename: str) -> None:
        if not file_data:
            raise BadRequestError("File tải lên không có dữ liệu")
        if len(file_data) > MAX_FILE_SIZE:
            raise BadRequestError("Dung lượng mẫu không được vượt quá 20 MB")

        loai_file = _loai_file_thuc_te(file_data)
        if loai_file == "dotx":
            raise BadRequestError(
                "Đây là file mẫu Word (.dotx). Mở bằng Word rồi 'Lưu thành' định dạng "
                "Word Document (.docx)."
            )
        if loai_file == "ooxml_khac":
            raise BadRequestError(
                "File này không phải văn bản Word. Nếu bạn đổi tên một file khác thành "
                ".docx thì mở bằng Word và lưu lại đúng định dạng."
            )
        if loai_file == "khong_phai_ooxml":
            raise BadRequestError(
                "File không đọc được như .docx. Có thể là .doc đời cũ hoặc file đã hỏng "
                "— mở bằng Word rồi lưu lại thành .docx."
            )

        if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
            raise BadRequestError(
                "Chỉ hỗ trợ mẫu .docx — mở bằng Word rồi lưu lại đúng định dạng này"
            )

    @staticmethod
    def _lam_sach_ten_file(filename: str) -> str:
        ten = Path(filename).name or "template.docx"
        stem = _RE_KY_TU_LA.sub("_", Path(ten).stem).strip("_")
        return f"{stem or 'template'}{Path(ten).suffix.lower()}"

    @staticmethod
    def _to_response(
        template: ContractTemplate, *, kem_fields: bool
    ) -> ContractTemplateResponse:
        return ContractTemplateResponse(
            id=template.id,
            title=template.title,
            original_filename=template.original_filename,
            document_type=DocumentType(template.document_type),
            status=template.status,
            error_message=template.error_message,
            created_at=template.created_at,
            fields=list(template.fields) if kem_fields else [],
        )


def _luu_ban_jinja(storage, template, docx_bytes: bytes, parsed_fields: list) -> None:
    """Dựng và lưu bản `.docx` đã thay dấu chấm bằng `{{field_key}}` — nhánh heuristic.

    KHÔNG có bước này thì trường heuristic điền xong vẫn KHÔNG xuất ra file được:
    `DocumentExporter` render bằng Jinja2, mà mẫu heuristic không có biến Jinja nào.

    Ghi ra key RIÊNG, giữ nguyên bản gốc (quyết định 2026-08-19) — hỏng bước này thì lần xuất
    sau tự lùi về bản gốc, không mất mẫu của người dùng. Vì thế mọi lỗi ở đây chỉ log, KHÔNG
    ném lên: mẫu vẫn parse thành công, chỉ là chưa xuất được trường heuristic.
    """
    from src.agents.nodes.placeholder_scanner import PlaceholderScanner
    from src.services.template_jinja_converter import (
        chuyen_sang_jinja_theo_vi_tri,
        khoa_ban_jinja,
    )

    # Hai bộ quét cùng ghi `detected_by="heuristic"` nhưng neo vị trí theo hai cách:
    #   * `PlaceholderScanner` (tìm dấu chấm) -> `hit_index`, phải quét lại file để đổi ra vị trí
    #   * `MinutesSectionScanner` (tìm nhãn mục) -> `vi_tri` sẵn, không cần quét lại
    # Quy về CÙNG danh sách vị trí trước khi ghi, để chỉ có một đường ghi ngược vào `.docx`.
    cap: list[tuple] = [
        (pf.vi_tri, pf.field_key)
        for pf in parsed_fields
        if pf.detected_by == "heuristic" and getattr(pf, "vi_tri", None) is not None
    ]

    theo_hit = [
        pf
        for pf in parsed_fields
        if pf.detected_by == "heuristic"
        and pf.hit_index is not None
        and getattr(pf, "vi_tri", None) is None
    ]
    if theo_hit:
        hits = PlaceholderScanner().quet(docx_bytes)
        for pf in theo_hit:
            if 0 <= pf.hit_index < len(hits):
                cap.append((hits[pf.hit_index].vi_tri, pf.field_key))
            else:
                logger.warning(
                    "Template %s: bỏ hit %s (ngoài phạm vi %s hit)",
                    template.id,
                    pf.hit_index,
                    len(hits),
                )

    if not cap:
        return

    try:
        ban_jinja = chuyen_sang_jinja_theo_vi_tri(
            docx_bytes,
            cap,
            khoa_nhieu_dong={
                pf.field_key for pf in parsed_fields if pf.field_type == "list"
            },
        )
        if ban_jinja is None:
            logger.warning(
                "Template %s: không dựng được bản Jinja — trường heuristic sẽ không xuất được",
                template.id,
            )
            return
        storage.upload_file(
            file_obj=BytesIO(ban_jinja),
            object_key=khoa_ban_jinja(template.storage_object_key),
            content_type=(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
        )
        logger.info("Template %s: đã lưu bản Jinja cho %s trường", template.id, len(cap))
    except Exception:
        logger.exception("Template %s: lưu bản Jinja thất bại — vẫn dùng bản gốc", template.id)


def parse_template_job(template_id: uuid.UUID) -> None:
    """RQ entrypoint (`src/queue.py`, queue `audio`) — chạy `TemplateFieldParser`, ghi
    `template_fields`, cập nhật `status`. Mở `Session` RIÊNG — worker không dùng chung
    session với request đã enqueue nó, cùng quy ước `audio_pipeline_service._chay_mot_giai_doan`.
    """
    from rq import get_current_job

    db = SessionLocal()
    try:
        template = db.get(ContractTemplate, template_id)
        if template is None:
            logger.error("Không tìm thấy contract_template %s", template_id)
            return

        storage = get_storage_service()
        docx_bytes = storage.download_file(template.storage_object_key)

        from src.agents.nodes.template_parser import TemplateFieldParser

        parser = TemplateFieldParser()
        with agent_user_context(template.user_id):
            parsed_fields = asyncio.run(parser.phan_tich(docx_bytes))

        for pf in parsed_fields:
            db.add(
                TemplateField(
                    template_id=template.id,
                    field_key=pf.field_key,
                    label=pf.label,
                    field_type=pf.field_type,
                    detected_by=pf.detected_by,
                    vai_goi_y=pf.vai_goi_y,
                    order_index=pf.order_index,
                )
            )

        _luu_ban_jinja(storage, template, docx_bytes, parsed_fields)

        template.status = ContractTemplateStatus.PARSED
        template.error_message = None
        db.commit()

    except Exception as exc:
        db.rollback()
        logger.exception("Parse contract_template %s thất bại", template_id)

        # Còn lượt retry -> ném lại cho RQ tự enqueue lần nữa, KHÔNG ghi status=failed vội —
        # cùng lý do `_chay_mot_giai_doan` (audio_pipeline_service.py): nuốt lỗi ở đây khiến
        # RQ tưởng job xong, Retry vô tác dụng.
        rq_job = get_current_job()
        if rq_job is not None and (rq_job.retries_left or 0) > 0:
            raise

        template = db.get(ContractTemplate, template_id)
        if template is not None:
            template.status = ContractTemplateStatus.FAILED
            # Do not misreport Modal/infrastructure failures as corrupt DOCX files.
            from src.services.modal_templateparser_v5 import (
                ModalTemplateParserError,
                ModalTemplateParserTimeout,
            )

            if isinstance(exc, ModalTemplateParserTimeout):
                template.error_message = (
                    "Qwen V5 xử lý mẫu quá thời gian chờ. Vui lòng thử lại sau."
                )
            elif isinstance(exc, ModalTemplateParserError):
                template.error_message = (
                    "Qwen V5 không xử lý được mẫu do lỗi dịch vụ suy luận. "
                    "Vui lòng thử lại sau."
                )
            else:
                template.error_message = (
                    "Không đọc được nội dung mẫu .docx. File có thể hỏng hoặc sai định dạng."
                )
            db.commit()
    finally:
        db.close()
