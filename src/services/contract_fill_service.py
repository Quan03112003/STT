"""Điền tự động mẫu từ facts của audio job/cuộc họp + HITL #2 + xuất `.docx`. Xem
docs/planning/contract_autofill_plan.md §3/§4/§5.3/§5.4.

Theo quy ước tầng service (xem `src/services/fact_service.py`): không import `fastapi`,
raise `AppError` cho lỗi nghiệp vụ, nhận `Session` từ ngoài truyền vào.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO

from redis.exceptions import RedisError
from rq import Retry
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import BadRequestError, ConflictError, ExternalServiceError, NotFoundError
from src.core.logging import get_logger
from src.db.enums import (
    CitationSourceType,
    ClaimType,
    ContractTemplateStatus,
    DocumentType,
    FactSourceType,
    FieldDetectionSource,
)
from src.db.models import (
    AudioJob,
    Citation,
    ContractTemplate,
    Fact,
    FilledDocument,
    FilledDocumentField,
    FilledDocumentFieldCandidate,
    Meeting,
    Person,
    SummaryItem,
    TemplateField,
    TranscriptSegment,
    User,
)
from src.db.session import SessionLocal
from src.models.contract import (
    FieldCandidateResponse,
    FilledDocumentDownloadResponse,
    FilledDocumentFieldResponse,
    FilledDocumentPreviewResponse,
    FilledDocumentResponse,
)
from src.models.contract import PreviewBlock, PreviewPart
from src.models.voice import CitationItem
from src.queue import get_queue
from src.services import meeting_service, meeting_transcript_service
from src.services.agent_telemetry_service import agent_user_context
from src.services.minutes_field_resolver import vai_cua_template_field
from src.services.storage_service import StorageError, get_storage_service

# Tái dùng NGUYÊN ACL check của voice_service thay vì chép lại — đây là logic BẢO MẬT (ai
# được xem job nào), chép lại tăng rủi ro lệch nhau giữa 2 bản khi có người sửa 1 chỗ quên
# chỗ kia. Chấp nhận import 1 hàm private xuyên module cho riêng trường hợp này.
from src.services.voice_service import _lay_job_cua_toi as _lay_audio_job_cua_toi

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _MinutesSourceData:
    title: str
    created_at: datetime | None
    duration_sec: int | None
    overview: str | None


class ContractFillService:
    """Một instance ứng với một `Session` — tạo mới cho mỗi request, giống pattern
    `FactReviewService`/`ContractTemplateService`."""

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # Tạo lần điền mới
    # ------------------------------------------------------------------

    def tao_moi(
        self,
        user_id: uuid.UUID,
        *,
        template_id: uuid.UUID,
        source_type: str,
        source_id: uuid.UUID,
    ) -> FilledDocumentResponse:
        if source_type not in {FactSourceType.AUDIO_JOB.value, FactSourceType.MEETING.value}:
            raise BadRequestError("source_type phải là 'audio_job' hoặc 'meeting'")

        template = self._lay_template_cua_toi(user_id, template_id)
        if template.status != ContractTemplateStatus.PARSED:
            raise BadRequestError(
                "Mẫu chưa nhận diện xong biến — đợi status='parsed' rồi thử lại"
            )

        if source_type == FactSourceType.AUDIO_JOB.value:
            # Tái dùng ACL của voice service để giữ hành vi audio_job hiện tại.
            _lay_audio_job_cua_toi(self._db, user_id, source_id)
        else:
            meeting = meeting_service._load_meeting(self._db, source_id)
            user = self._db.get(User, user_id)
            if user is None:
                raise NotFoundError("Không tìm thấy người dùng")
            meeting_transcript_service._require_meeting_member(meeting, user)

        self._chan_neu_khong_co_fact(source_type, source_id)

        filled = FilledDocument(
            template_id=template.id,
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
            status="processing",
        )
        self._db.add(filled)
        self._db.commit()
        self._db.refresh(filled)

        self._enqueue_fill(filled)
        self._db.refresh(filled)
        return self._to_response(filled, kem_fields=False)

    def _enqueue_fill(self, filled: FilledDocument) -> None:
        """Cùng lý do `ContractTemplateService._enqueue_parse`: enqueue nằm CHUNG request với
        tạo record, nên lỗi phải báo ngay tại đây, không để record kẹt `processing` im lặng."""
        settings = get_settings()
        try:
            get_queue().enqueue(
                fill_document_job,
                filled.id,
                retry=Retry(max=settings.rq_max_retry, interval=[30, 120]),
            )
        except RedisError as exc:
            filled.status = "failed"
            filled.error_message = "Hàng đợi xử lý chưa sẵn sàng — thử lại"
            self._db.commit()
            raise ExternalServiceError(
                "Hàng đợi xử lý chưa sẵn sàng. Khởi động Redis bằng "
                "`docker compose up -d redis` rồi thử lại."
            ) from exc

    # ------------------------------------------------------------------
    # Đọc
    # ------------------------------------------------------------------

    def lay_chi_tiet_cua_toi(
        self, user_id: uuid.UUID, filled_document_id: uuid.UUID
    ) -> FilledDocumentResponse:
        filled = self._lay_filled_cua_toi(user_id, filled_document_id)
        return self._to_response(filled, kem_fields=True)

    # ------------------------------------------------------------------
    # HITL #2 — sửa tay hoặc chọn candidate
    # ------------------------------------------------------------------

    def cap_nhat_truong(
        self,
        user_id: uuid.UUID,
        filled_document_id: uuid.UUID,
        field_id: uuid.UUID,
        *,
        value: str,
    ) -> FilledDocumentFieldResponse:
        filled = self._lay_filled_cua_toi(user_id, filled_document_id)
        field = self._db.get(FilledDocumentField, field_id)
        if field is None or field.filled_document_id != filled.id:
            raise NotFoundError("Không tìm thấy trường")

        da_sua_gia_tri = value != field.value
        # Rỗng vẫn GHI (thành ""), không đổi về None: `None` nghĩa là "hệ thống không tìm thấy",
        # còn `""` nghĩa là "người dùng đã xem và xác nhận mục này để trống" — hai trạng thái
        # khác nhau, gộp lại thì màn HITL không phân biệt được đã duyệt hay chưa.
        field.value = value
        field.needs_review = False
        field.edited_by_user = field.edited_by_user or da_sua_gia_tri
        self._db.commit()
        self._db.refresh(field)

        citation_theo_fact = self._lay_citation_theo_fact(
            [field.source_fact_id] if field.source_fact_id else []
        )
        return self._field_to_response(field, citation_theo_fact)

    def _render_docx(
        self, filled, template, storage, *, danh_dau_o_trong: bool
    ) -> bytes:
        """Render `.docx` từ mẫu + giá trị hiện tại. KHÔNG upload, KHÔNG đổi trạng thái.

        Dùng chung cho `xuat_ban` (rồi mới upload R2) và `xem_truoc_docx` (trả thẳng cho trình
        duyệt). Gom một chỗ để bản xem trước và file tải về không bao giờ khác nhau — hai
        đường render riêng là cách chắc chắn nhất để chúng lệch nhau sau vài lần sửa.

        `danh_dau_o_trong=True` -> ô chưa có giá trị hiện "[CẦN ĐIỀN]" thay vì để trắng.
        """
        template_bytes = self._tai_mau_de_render(storage, template)
        tf_theo_id = {
            tf.id: tf
            for tf in self._db.scalars(
                select(TemplateField).where(TemplateField.template_id == template.id)
            ).all()
        }
        gia_tri = {tf.field_key: "" for tf in tf_theo_id.values()}
        field_types = {tf.field_key: tf.field_type.value for tf in tf_theo_id.values()}
        for f in filled.fields:
            tf = tf_theo_id.get(f.template_field_id)
            if tf is None:
                continue
            if f.value:
                gia_tri[tf.field_key] = f.value
            elif danh_dau_o_trong:
                gia_tri[tf.field_key] = "[CẦN ĐIỀN]"

        from src.services.document_exporter import DocumentExporter

        return DocumentExporter().xuat_docx(
            template_bytes,
            gia_tri,
            field_types=field_types,
            la_ban_nhap=any(f.needs_review for f in filled.fields),
        )

    def xem_truoc_docx(self, user_id: uuid.UUID, filled_document_id: uuid.UUID) -> bytes:
        """Bytes `.docx` để trình duyệt render bản Word THẬT — không đụng R2, không đổi
        `status`, không cần `allow_draft`.

        Khác `xuat_ban` ở đúng chỗ đó: xuất bản là một HÀNH ĐỘNG (ghi file lên R2, đánh dấu
        `exported`, sinh link chia sẻ được), còn xem trước chỉ là nhìn. Gộp hai thứ khiến mỗi
        lần liếc qua bản nháp lại đẻ ra một file trên R2 và một mốc "đã xuất" sai sự thật.
        """
        filled = self._lay_filled_cua_toi(user_id, filled_document_id)
        if filled.status == "processing":
            raise BadRequestError("Đang điền tự động, đợi xong rồi mới xem trước được")
        template = self._db.get(ContractTemplate, filled.template_id)
        if template is None:
            raise NotFoundError("Không tìm thấy mẫu của tài liệu này")
        return self._render_docx(
            filled, template, get_storage_service(), danh_dau_o_trong=True
        )

    def xem_truoc_pdf(self, user_id: uuid.UUID, filled_document_id: uuid.UUID) -> bytes:
        """PDF dàn trang THẬT của bản nháp — bản xem trước sát Word nhất hiện có.

        Ném `ExternalServiceError` khi máy chủ không có LibreOffice lẫn Word: giao diện bắt lỗi
        này để lùi về tab `docx-preview` kèm lý do, thay vì hiện một khung trắng không rõ vì
        sao. KHÔNG tự dựng một bản PDF "gần đúng" thay thế — tab này tồn tại chỉ vì cần bản
        chuẩn.
        """
        from src.services.docx_to_pdf import bo_chuyen_kha_dung, chuyen_sang_pdf

        docx_bytes = self.xem_truoc_docx(user_id, filled_document_id)
        if bo_chuyen_kha_dung() is None:
            raise ExternalServiceError(
                "Máy chủ chưa cài LibreOffice nên không dựng được bản in PDF. "
                "Dùng tab 'Bản Word' để xem, hoặc tải file .docx về."
            )
        pdf = chuyen_sang_pdf(docx_bytes)
        if pdf is None:
            raise ExternalServiceError("Chuyển bản nháp sang PDF thất bại")
        return pdf

    # ------------------------------------------------------------------
    # Xem trước (bản nháp sống, chỉnh trực tiếp)
    # ------------------------------------------------------------------

    def xem_truoc(
        self, user_id: uuid.UUID, filled_document_id: uuid.UUID
    ) -> FilledDocumentPreviewResponse:
        """Dựng bản xem trước từ CHÍNH file mẫu đã chuyển Jinja.

        Không dựng lại bố cục ở frontend: mẫu là của người dùng, mỗi mẫu một kiểu, nên bất kỳ
        bản dựng lại nào cũng sẽ lệch với file xuất ra — mà lệch ở đây nghĩa là người dùng
        duyệt một đằng, sếp nhận một nẻo. Đọc thẳng file rồi cắt `{{field_key}}` thành ô điền
        được là cách duy nhất giữ hai bên khớp nhau.

        KHÔNG render bằng `docxtpl`: render ra `.docx` nhị phân thì trình duyệt không hiện
        được, và cũng mất luôn thông tin "chỗ này là ô nào" — thứ mà việc sửa trực tiếp cần.
        """
        filled = self._lay_filled_cua_toi(user_id, filled_document_id)
        if filled.status == "processing":
            raise BadRequestError("Đang điền tự động, đợi xong rồi mới xem trước được")

        template = self._db.get(ContractTemplate, filled.template_id)
        if template is None:
            raise NotFoundError("Không tìm thấy mẫu của tài liệu này")

        tf_theo_id = {
            tf.id: tf
            for tf in self._db.scalars(
                select(TemplateField).where(TemplateField.template_id == template.id)
            ).all()
        }
        truong_theo_key: dict[str, tuple] = {}
        for f in filled.fields:
            tf = tf_theo_id.get(f.template_field_id)
            if tf is not None:
                truong_theo_key[tf.field_key] = (f, tf)

        docx_bytes = self._tai_mau_de_render(get_storage_service(), template)
        blocks, bi_cat = _dung_blocks(docx_bytes, truong_theo_key)
        return FilledDocumentPreviewResponse(
            filled_document_id=filled.id, blocks=blocks, bi_cat=bi_cat
        )

    # ------------------------------------------------------------------
    # Xuất file
    # ------------------------------------------------------------------

    @staticmethod
    def _tai_mau_de_render(storage, template) -> bytes:
        """Ưu tiên bản đã chuyển sang Jinja; không có thì lùi về bản gốc.

        Mẫu heuristic (dấu chấm `……`) không có biến Jinja nào, nên render bản GỐC sẽ trả lại
        file y nguyên và mọi giá trị đã điền bị bỏ im lặng. Bản `.jinja.docx` do
        `parse_template_job` dựng mới là bản render được.

        Lùi về bản gốc là đúng cho: mẫu Jinja thuần (không cần chuyển), mẫu parse từ trước khi
        có bước này, và mẫu mà bước chuyển đã thất bại.
        """
        from src.services.template_jinja_converter import khoa_ban_jinja

        try:
            return storage.download_file(khoa_ban_jinja(template.storage_object_key))
        except Exception:
            pass
        try:
            return storage.download_file(template.storage_object_key)
        except StorageError as exc:
            raise ExternalServiceError("Không tải được mẫu gốc từ R2") from exc

    def xuat_ban(
        self,
        user_id: uuid.UUID,
        filled_document_id: uuid.UUID,
        *,
        allow_draft: bool = False,
    ) -> FilledDocumentDownloadResponse:
        filled = self._lay_filled_cua_toi(user_id, filled_document_id)
        if filled.status == "processing":
            raise BadRequestError("Đang điền tự động, đợi xong rồi mới xuất được")

        fields = list(filled.fields)
        con_can_xem_lai = any(f.needs_review for f in fields)
        if con_can_xem_lai and not allow_draft:
            raise ConflictError(
                "Còn trường cần xác nhận trước khi xuất — hoặc gọi lại với allow_draft=true "
                "để xuất bản nháp"
            )

        template = self._db.get(ContractTemplate, filled.template_id)

        # Nội dung y nguyên so với lần xuất trước -> KHÔNG chạy lại gì cả, chỉ ký lại URL.
        # Chặn ở ĐÂY (trước khi tải mẫu về) chứ không chặn ở bước upload: phần đắt nhất là
        # tải mẫu từ R2 + render `docxtpl`, chặn muộn thì vẫn tốn đúng chỗ đó.
        dau_hien_tai = _dau_noi_dung(filled, allow_draft)
        if (
            filled.status == "exported"
            and filled.exported_object_key
            and _dau_da_xuat.get(filled.id) == dau_hien_tai
        ):
            logger.info(
                "Xuất lại filled_document %s: nội dung không đổi — dùng lại file cũ",
                filled.id,
            )
            return self._url_tai_ve(filled)

        storage = get_storage_service()
        docx_bytes = self._render_docx(
            filled, template, storage, danh_dau_o_trong=allow_draft
        )

        object_key = f"templates/{user_id}/{template.id}/filled/{filled.id}.docx"
        try:
            storage.upload_file(
                file_obj=BytesIO(docx_bytes),
                object_key=object_key,
                content_type=(
                    "application/vnd.openxmlformats-officedocument"
                    ".wordprocessingml.document"
                ),
            )
        except StorageError as exc:
            raise ExternalServiceError("Không upload được file đã xuất lên R2") from exc

        filled.status = "exported"
        filled.exported_object_key = object_key
        filled.exported_format = "docx"
        filled.exported_at = datetime.now(UTC)
        self._db.commit()

        _ghi_dau_da_xuat(filled.id, dau_hien_tai)
        return self._url_tai_ve(filled)

    def lay_url_tai_ve(
        self, user_id: uuid.UUID, filled_document_id: uuid.UUID
    ) -> FilledDocumentDownloadResponse:
        filled = self._lay_filled_cua_toi(user_id, filled_document_id)
        if filled.status != "exported" or not filled.exported_object_key:
            raise BadRequestError("Tài liệu chưa được xuất — gọi POST .../export trước")
        return self._url_tai_ve(filled)

    def _url_tai_ve(self, filled: FilledDocument) -> FilledDocumentDownloadResponse:
        settings = get_settings()
        try:
            url = get_storage_service().create_download_url(filled.exported_object_key)
        except StorageError as exc:
            raise ExternalServiceError("Không tạo được đường tải file") from exc
        return FilledDocumentDownloadResponse(
            url=url, expires_in=settings.r2_presigned_url_expire_seconds
        )

    # ------------------------------------------------------------------
    # ACL
    # ------------------------------------------------------------------

    def _chan_neu_khong_co_fact(self, source_type: str, source_id: uuid.UUID) -> None:
        """Chặn sớm khi nguồn CHƯA có fact nào dùng được.

        Đây là lỗ hổng đo được khi chạy thật: job đã transcribe nhưng CHƯA bấm "Tóm tắt bằng
        AI" -> `facts` rỗng -> `FieldMapper` trả mọi trường None mà thậm chí không gọi LLM ->
        màn HITL #2 hiện "Chưa tìm thấy trong cuộc họp" ở mọi dòng. Thông điệp đó SAI VÀ GÂY
        HIỂU NHẦM: cuộc họp có nói, chỉ là bước phân tích chưa từng chạy — người dùng đi soi
        `_kiem_tra_verbatim` trong khi lỗi nằm ở chỗ hoàn toàn khác.

        Đếm ĐÚNG tập fact mà `fill_document_job` sẽ dùng (kể cả bộ lọc `needs_review=False`),
        không phải tập fact tổng — nếu không thì vẫn lọt ca "có fact nhưng chưa duyệt cái nào".
        """
        fact_source_type = FactSourceType(source_type).value
        so_fact = self._db.scalar(
            select(func.count())
            .select_from(Fact)
            .where(
                Fact.source_type == fact_source_type,
                Fact.source_id == source_id,
                Fact.needs_review.is_(False),
            )
        )
        if so_fact:
            return

        co_fact_chua_duyet = self._db.scalar(
            select(func.count())
            .select_from(Fact)
            .where(
                Fact.source_type == fact_source_type,
                Fact.source_id == source_id,
            )
        )
        if co_fact_chua_duyet:
            raise BadRequestError(
                "Cuộc họp này có dữ liệu trích xuất nhưng chưa mục nào được duyệt. "
                "Hãy duyệt các mục ở phần xem lại rồi thử điền lại."
            )
        raise BadRequestError(
            "Cuộc họp này chưa được phân tích nên chưa có dữ liệu để điền. "
            "Hãy bấm \"Tóm tắt bằng AI\" cho nguồn trước, rồi quay lại điền tài liệu."
        )

    def _lay_template_cua_toi(
        self, user_id: uuid.UUID, template_id: uuid.UUID
    ) -> ContractTemplate:
        template = self._db.get(ContractTemplate, template_id)
        if template is None or template.user_id != user_id:
            raise NotFoundError("Không tìm thấy mẫu hợp đồng")
        return template

    def _lay_filled_cua_toi(
        self, user_id: uuid.UUID, filled_document_id: uuid.UUID
    ) -> FilledDocument:
        filled = self._db.get(FilledDocument, filled_document_id)
        if filled is None or filled.user_id != user_id:
            raise NotFoundError("Không tìm thấy tài liệu đã điền")
        return filled

    # ------------------------------------------------------------------
    # Chuyển ORM -> response
    # ------------------------------------------------------------------

    def _to_response(
        self, filled: FilledDocument, *, kem_fields: bool
    ) -> FilledDocumentResponse:
        fields_resp: list[FilledDocumentFieldResponse] = []
        if kem_fields:
            fields = list(filled.fields)
            fact_ids = [f.source_fact_id for f in fields if f.source_fact_id]
            citation_theo_fact = self._lay_citation_theo_fact(fact_ids)
            fields_resp = [
                self._field_to_response(f, citation_theo_fact) for f in fields
            ]

        return FilledDocumentResponse(
            id=filled.id,
            template_id=filled.template_id,
            source_type=filled.source_type,
            source_id=filled.source_id,
            status=filled.status,
            error_message=filled.error_message,
            exported_format=filled.exported_format,
            exported_at=filled.exported_at,
            created_at=filled.created_at,
            fields=fields_resp,
        )

    @staticmethod
    def _field_to_response(
        field: FilledDocumentField,
        citation_theo_fact: dict[uuid.UUID, list[CitationItem]],
    ) -> FilledDocumentFieldResponse:
        tf = field.template_field
        return FilledDocumentFieldResponse(
            id=field.id,
            template_field_id=field.template_field_id,
            field_key=tf.field_key,
            label=tf.label,
            field_type=tf.field_type,
            detected_by=tf.detected_by,
            vai_goi_y=tf.vai_goi_y,
            co_vai=vai_cua_template_field(tf) is not None,
            value=field.value,
            confidence=field.confidence,
            needs_review=field.needs_review,
            edited_by_user=field.edited_by_user,
            source_fact_id=field.source_fact_id,
            candidates=[
                FieldCandidateResponse.model_validate(c) for c in field.candidates
            ],
            citations=(
                citation_theo_fact.get(field.source_fact_id, [])
                if field.source_fact_id
                else []
            ),
        )

    def _lay_citation_theo_fact(
        self, fact_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[CitationItem]]:
        """Bằng chứng của các fact nguồn — dùng để FE bấm 'Nghe lại đoạn gốc'. Đọc thẳng
        citation của FACT gốc (`claim_type=fact`), KHÔNG phải bản sao `template_field` đã ghi
        lúc `fill_document_job` chạy — cùng 1 query N+1-safe như
        `chat_service._lay_citation_theo_fact`."""
        fact_ids = [f for f in fact_ids if f]
        if not fact_ids:
            return {}

        rows = self._db.scalars(
            select(Citation)
            .where(Citation.claim_type == ClaimType.FACT, Citation.claim_id.in_(fact_ids))
            .order_by(Citation.start_ms)
        ).all()

        id_doan = {r.source_id for r in rows if r.source_id}
        goc_theo_doan: dict[uuid.UUID, str | None] = {}
        if id_doan:
            goc_theo_doan = dict(
                self._db.execute(
                    select(TranscriptSegment.id, TranscriptSegment.text_raw).where(
                        TranscriptSegment.id.in_(id_doan)
                    )
                ).all()
            )

        ket_qua: dict[uuid.UUID, list[CitationItem]] = {}
        for row in rows:
            ket_qua.setdefault(row.claim_id, []).append(
                CitationItem(
                    quote=row.quote,
                    text_raw=goc_theo_doan.get(row.source_id),
                    start_ms=row.start_ms,
                    end_ms=row.end_ms,
                )
            )
        return ket_qua


def _dien_bang_minutes_resolver(
    db: Session,
    filled: FilledDocument,
    template_fields: list[TemplateField],
    facts: list[Fact],
    segments: list[TranscriptSegment],
) -> tuple[list, list[TemplateField]]:
    """Nạp dữ liệu có cấu trúc (nguồn/`SummaryItem`/tên người) rồi chạy
    `MinutesFieldResolver`. Tách khỏi `fill_document_job` để hàm đó không phình to — đây là
    hàm module-level (không phải method) vì chỉ `fill_document_job` gọi, cùng quy ước
    `_ghi_ket_qua_dien`/`_lay_citation_rows_theo_fact` ở trên.
    """
    from src.services.minutes_field_resolver import MinutesFieldResolver

    speaker_names: dict[uuid.UUID, str] = {}
    if filled.source_type == FactSourceType.MEETING.value:
        meeting = db.get(Meeting, filled.source_id)
        if meeting is None:
            source = None
            summary_filter = SummaryItem.meeting_id == filled.source_id
        else:
            source = _MinutesSourceData(
                title=meeting.title,
                created_at=meeting.started_at,
                duration_sec=meeting_service._duration_sec(meeting),
                overview=meeting.overview,
            )
            summary_filter = SummaryItem.meeting_id == filled.source_id
            speaker_names = {
                speaker.speaker_user_id: speaker.speaker_label
                for speaker in meeting_transcript_service._build_speakers(db, meeting)
            }
    else:
        job = db.get(AudioJob, filled.source_id)
        source = (
            _MinutesSourceData(
                title=job.title,
                created_at=job.created_at,
                duration_sec=job.duration_sec,
                overview=job.summary_text,
            )
            if job is not None
            else None
        )
        summary_filter = SummaryItem.job_id == filled.source_id

    if source is None:
        # Nguồn đã được validate lúc tao_moi, nhưng có thể bị xoá sau khi enqueue.
        logger.warning(
            "MinutesFieldResolver: %s %s không còn tồn tại — bỏ qua, dùng FieldMapper",
            filled.source_type,
            filled.source_id,
        )
        return [], template_fields

    summary_items = list(db.scalars(select(SummaryItem).where(summary_filter)).all())

    # Trích dẫn của các ý tóm tắt — đường DUY NHẤT nối một ý về lại người đã nói ra nó, cần cho
    # mục "Ý kiến phát biểu của từng thành viên". Query theo `claim_id` (có index
    # `ix_citations_claim`) chứ không quét cả bảng.
    trich_dan: list[Citation] = []
    if summary_items:
        trich_dan = list(
            db.scalars(
                select(Citation).where(
                    Citation.claim_type == ClaimType.SUMMARY_ITEM.value,
                    Citation.claim_id.in_([it.id for it in summary_items]),
                    Citation.source_type == CitationSourceType.TRANSCRIPT_SEGMENT.value,
                )
            ).all()
        )

    ten_nguoi: dict[uuid.UUID, str] = {}
    person_ids = {s.speaker_person_id for s in segments if s.speaker_person_id is not None}
    if person_ids:
        for person in db.scalars(select(Person).where(Person.id.in_(person_ids))).all():
            ten_nguoi[person.id] = person.full_name
    owner_ids = {f.owner_user_id for f in facts if f.owner_user_id is not None}
    if owner_ids:
        for user in db.scalars(select(User).where(User.id.in_(owner_ids))).all():
            ten_nguoi[user.id] = user.full_name
    ten_nguoi.update(speaker_names)

    resolver = MinutesFieldResolver(
        job=source,
        facts=facts,
        segments=segments,
        summary_items=summary_items,
        ten_nguoi=ten_nguoi,
        trich_dan=trich_dan,
    )
    return resolver.giai_quyet(template_fields)


def fill_document_job(filled_document_id: uuid.UUID) -> None:
    """RQ entrypoint (`src/queue.py`, queue `audio`) — chạy `FieldMapper`, ghi
    `filled_document_fields` + `filled_document_field_candidates` + citation sao chép từ fact
    nguồn, cập nhật `status`. Mở `Session` RIÊNG, cùng quy ước
    `contract_template_service.parse_template_job`/`audio_pipeline_service._chay_mot_giai_doan`.
    """
    from rq import get_current_job

    db = SessionLocal()
    try:
        filled = db.get(FilledDocument, filled_document_id)
        if filled is None:
            logger.error("Không tìm thấy filled_document %s", filled_document_id)
            return

        template = db.get(ContractTemplate, filled.template_id)
        template_fields = list(
            db.scalars(
                select(TemplateField)
                .where(TemplateField.template_id == filled.template_id)
                .order_by(TemplateField.order_index)
            ).all()
        )
        # `needs_review.is_(False)` loại fact mà Critic đã đánh dấu yếu. Cờ này không lưu
        # provenance duyệt của con người, nên resolver vẫn bắt nội dung AI qua HITL #2 trước
        # khi xuất. Áp dụng chung cho cả hai nhánh; không nới cổng lọc tại đây.
        fact_source_type = FactSourceType(filled.source_type).value
        facts = list(
            db.scalars(
                select(Fact).where(
                    Fact.source_type == fact_source_type,
                    Fact.source_id == filled.source_id,
                    Fact.needs_review.is_(False),
                )
            ).all()
        )
        if filled.source_type == FactSourceType.MEETING.value:
            segments = meeting_transcript_service._load_segments(db, filled.source_id)
        else:
            segments = list(
                db.scalars(
                    select(TranscriptSegment).where(
                        TranscriptSegment.job_id == filled.source_id
                    )
                ).all()
            )

        ket_qua: list = []
        truong_can_field_mapper = template_fields

        if template is not None and template.document_type == DocumentType.MINUTES.value:
            ket_qua, truong_can_field_mapper = _dien_bang_minutes_resolver(
                db, filled, template_fields, facts, segments
            )

        if truong_can_field_mapper:
            from src.agents.nodes.field_mapper import FieldMapper

            settings = get_settings()
            mapper = FieldMapper(
                confidence_threshold=settings.contract_field_confidence_threshold
            )
            with agent_user_context(filled.user_id):
                ket_qua = ket_qua + asyncio.run(
                    mapper.dien_cac_truong(truong_can_field_mapper, facts, segments)
                )

        _ghi_ket_qua_dien(db, filled, template_fields, ket_qua)

        filled.status = "ready"
        filled.error_message = None
        db.commit()

    except Exception as exc:
        db.rollback()
        logger.exception("Điền tự động filled_document %s thất bại", filled_document_id)

        rq_job = get_current_job()
        if rq_job is not None and (rq_job.retries_left or 0) > 0:
            raise

        filled = db.get(FilledDocument, filled_document_id)
        if filled is not None:
            filled.status = "failed"
            filled.error_message = str(exc)[:2000]
            db.commit()
    finally:
        db.close()


def _ghi_ket_qua_dien(
    db: Session,
    filled: FilledDocument,
    template_fields: list[TemplateField],
    ket_qua: list,
) -> None:
    """Ghi `filled_document_fields` + candidates + citation sao chép từ fact nguồn.

    Hàm module-level (không phải method) — chỉ `fill_document_job` gọi, tách riêng cho dễ
    đọc/test độc lập với phần mở/đóng Session.
    """
    tf_theo_key = {tf.field_key: tf for tf in template_fields}
    citation_theo_fact = _lay_citation_rows_theo_fact(
        db,
        [r.source_fact_id for r in ket_qua if r.source_fact_id]
        + [c.source_fact_id for r in ket_qua for c in r.candidates if c.source_fact_id],
    )

    for r in ket_qua:
        tf = tf_theo_key.get(r.field_key)
        if tf is None:
            continue

        field_row = FilledDocumentField(
            filled_document_id=filled.id,
            template_field_id=tf.id,
            value=r.value,
            confidence=r.confidence,
            needs_review=(
                True
                if tf.detected_by == FieldDetectionSource.HEURISTIC.value
                else r.needs_review
            ),
            source_fact_id=r.source_fact_id,
        )
        db.add(field_row)
        db.flush()  # cần field_row.id cho candidates/citations bên dưới

        for rank, c in enumerate(r.candidates, start=1):
            db.add(
                FilledDocumentFieldCandidate(
                    filled_document_field_id=field_row.id,
                    candidate_value=c.value,
                    plausibility=c.plausibility,
                    source_fact_id=c.source_fact_id,
                    rank=rank,
                )
            )

        if r.source_fact_id:
            for cit in citation_theo_fact.get(r.source_fact_id, []):
                db.add(
                    Citation(
                        claim_type=ClaimType.TEMPLATE_FIELD.value,
                        claim_id=field_row.id,
                        source_type=cit.source_type,
                        source_id=cit.source_id,
                        quote=cit.quote,
                        start_ms=cit.start_ms,
                        end_ms=cit.end_ms,
                    )
                )
    db.flush()


def _lay_citation_rows_theo_fact(
    db: Session, fact_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[Citation]]:
    """Citation THÔ (không phải `CitationItem` Pydantic) của các fact nguồn — để SAO CHÉP
    thành citation mới cho `filled_document_fields` (`claim_type='template_field'`)."""
    fact_ids = [f for f in fact_ids if f]
    if not fact_ids:
        return {}
    rows = db.scalars(
        select(Citation).where(
            Citation.claim_type == ClaimType.FACT, Citation.claim_id.in_(set(fact_ids))
        )
    ).all()
    ket_qua: dict[uuid.UUID, list[Citation]] = {}
    for row in rows:
        ket_qua.setdefault(row.claim_id, []).append(row)
    return ket_qua


# Dấu nội dung của lần xuất gần nhất, theo `filled_document_id`.
#
# Trong TIẾN TRÌNH, cố ý — cùng lựa chọn với `docx_to_pdf._dem_pdf`. Đây là bộ nhớ đệm thuần
# tối ưu: mất nó (restart, hoặc Render chạy nhiều tiến trình) chỉ khiến một lần xuất chạy lại
# như cũ, không sai kết quả bao giờ. Đưa lên DB thì phải thêm cột + migration cho một thứ mà
# hỏng cũng không hại gì.
_dau_da_xuat: dict[uuid.UUID, str] = {}
_SO_DAU_GIU = 64


def _khoa_truong(field) -> str:
    """Key sắp xếp tách riêng thành hàm (ràng buộc OOP của dự án: không dùng `lambda`)."""
    return str(field.template_field_id)


def _dau_noi_dung(filled: FilledDocument, allow_draft: bool) -> str:
    """Vân tay của thứ sẽ được render, tính từ GIÁ TRỊ các trường chứ không phải từ file.

    Không băm file `.docx` đã render: muốn có nó thì phải render xong rồi, tức đã tốn đúng
    phần đắt nhất. Băm giá trị thì rẻ và đủ chính xác — mẫu không đổi (`template_id`), giá trị
    không đổi thì file render ra chắc chắn giống hệt.

    `allow_draft` nằm trong vân tay vì nó đổi NỘI DUNG: ô trống hiện "[CẦN ĐIỀN]" thay vì để
    trắng. `needs_review` cũng vậy — nó quyết định có đóng dấu "BẢN NHÁP" lên đầu file không.
    """
    phan = [str(filled.template_id), "nhap" if allow_draft else "chinh"]
    for field in sorted(filled.fields, key=_khoa_truong):
        phan.append(
            f"{field.template_field_id}\x1f{field.value or ''}\x1f{int(field.needs_review)}"
        )
    return hashlib.sha256("\x1e".join(phan).encode("utf-8")).hexdigest()


def _ghi_dau_da_xuat(filled_id: uuid.UUID, dau: str) -> None:
    if filled_id not in _dau_da_xuat and len(_dau_da_xuat) >= _SO_DAU_GIU:
        # Bỏ bản CŨ NHẤT (dict giữ thứ tự chèn) — tài liệu vừa xuất mới là cái người dùng đang
        # bấm đi bấm lại.
        _dau_da_xuat.pop(next(iter(_dau_da_xuat)))
    _dau_da_xuat[filled_id] = dau


# ---------------------------------------------------------------------------
# Dựng bản xem trước (module-level, chỉ `ContractFillService.xem_truoc` gọi — cùng quy ước
# `_ghi_ket_qua_dien`/`_dien_bang_minutes_resolver` ở trên)
# ---------------------------------------------------------------------------

# Biến Jinja trong bản `.docx` đã chuyển (`template_jinja_converter`). Cùng cú pháp docxtpl
# render, nên cắt ở đây và render lúc xuất file luôn nhìn thấy đúng một tập biến.
_BIEN_JINJA = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")

# Mẫu dài quá thì payload phình và trình duyệt khựng. 400 khối đủ cho mọi biên bản thực tế
# (mẫu dài nhất đo được: 26 đoạn); vượt ngưỡng thì cắt và BÁO cho FE biết, không im lặng.
_TOI_DA_KHOI = 400

_CAN_LE = {0: "left", 1: "center", 2: "right", 3: "justify"}


def _dung_blocks(docx_bytes: bytes, truong_theo_key: dict) -> tuple[list, bool]:
    """`.docx` (bản Jinja) -> danh sách khối cho FE render."""
    from docx import Document as _Doc

    document = _Doc(BytesIO(docx_bytes))
    blocks: list[PreviewBlock] = []

    for paragraph in document.paragraphs:
        blocks.append(
            PreviewBlock(
                kind="paragraph",
                align=_CAN_LE.get(
                    paragraph.alignment if paragraph.alignment is None else int(paragraph.alignment)
                ),
                dam=_doan_in_dam(paragraph),
                parts=_cat_thanh_parts(paragraph.text, truong_theo_key),
            )
        )
        if len(blocks) >= _TOI_DA_KHOI:
            return blocks, True

    for table in document.tables:
        rows: list[list[list[PreviewPart]]] = []
        for row in table.rows:
            rows.append(
                [_cat_thanh_parts(cell.text, truong_theo_key) for cell in row.cells]
            )
        blocks.append(PreviewBlock(kind="table", rows=rows))
        if len(blocks) >= _TOI_DA_KHOI:
            return blocks, True

    return blocks, False


def _doan_in_dam(paragraph) -> bool:
    """Đoạn coi là in đậm khi MỌI run có chữ đều đậm — dùng để bản xem trước phân biệt tiêu đề
    với thân bài. `run.bold` là `None` khi độ đậm đến từ character style (mẫu tải trên mạng hay
    dùng `rStyle="Strong"`), nên phải kiểm cả hai chỗ."""
    from docx.oxml.ns import qn

    co_chu = False
    for run in paragraph.runs:
        if not run.text.strip():
            continue
        co_chu = True
        if run.bold:
            continue
        rpr = run._element.find(qn("w:rPr"))
        style = rpr.find(qn("w:rStyle")) if rpr is not None else None
        if style is not None and style.get(qn("w:val")) in {"Strong", "Emphasis"}:
            continue
        return False
    return co_chu


def _cat_thanh_parts(text: str, truong_theo_key: dict) -> list:
    """Cắt `"Hôm nay vào hồi {{gio}} ngày {{ngay}}"` thành xen kẽ chữ-cố-định / ô-điền.

    Biến KHÔNG có trường tương ứng (mẫu Jinja người dùng tự soạn có biến lạ) được giữ nguyên
    dạng chữ, không nuốt: nuốt đi thì bản xem trước trông đủ trong khi file xuất ra vẫn còn
    `{{ten_bien}}` chình ình.
    """
    parts: list[PreviewPart] = []
    vi_tri = 0
    for khop in _BIEN_JINJA.finditer(text):
        if khop.start() > vi_tri:
            parts.append(PreviewPart(kind="text", text=text[vi_tri : khop.start()]))
        vi_tri = khop.end()

        cap = truong_theo_key.get(khop.group(1))
        if cap is None:
            parts.append(PreviewPart(kind="text", text=khop.group(0)))
            continue
        field, tf = cap
        parts.append(
            PreviewPart(
                kind="field",
                field_id=field.id,
                field_key=tf.field_key,
                label=tf.label,
                field_type=tf.field_type.value,
                value=field.value,
                needs_review=field.needs_review,
            )
        )

    if vi_tri < len(text):
        parts.append(PreviewPart(kind="text", text=text[vi_tri:]))
    return parts
