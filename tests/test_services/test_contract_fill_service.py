"""Kiểm `ContractFillService` (ACL, HITL #2, export gate) và `fill_document_job` (RQ).

Upload/download R2 thật, enqueue RQ thật và LLM thật không chạy trong test — monkeypatch ở
đúng ranh giới đó (cùng cách `test_contract_template_service.py` đã làm), giữ nguyên toàn bộ
logic thật của service (ACL, DB write, gate xuất file).
"""

import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from docx import Document

from src.agents.nodes import field_mapper as fm
from src.agents.nodes.field_mapper import DanhSachTruongDaDienTho, TruongDaDienTho, UngVienTruong
from src.core.exceptions import BadRequestError, ConflictError, NotFoundError
from src.db.enums import (
    CitationSourceType,
    ClaimType,
    DocumentType,
    FactSourceType,
    MeetingStatus,
    UserRole,
)
from src.db.models import (
    AudioJob,
    Citation,
    ContractTemplate,
    Fact,
    FilledDocument,
    FilledDocumentField,
    Meeting,
    MeetingParticipant,
    TemplateField,
    TranscriptSegment,
    User,
)
from src.services import contract_fill_service as cfs
from src.services.contract_fill_service import ContractFillService, fill_document_job


class _SessionKhongDong:
    """Bọc quanh session thật của fixture `db_session`, biến `.close()` thành no-op — cùng
    lý do đã dùng ở `test_contract_template_service.py`: `fill_document_job` tự mở/đóng
    session riêng, monkeypatch trả thẳng `db_session` sẽ làm `.close()` đóng luôn fixture."""

    def __init__(self, session) -> None:
        self._session = session

    def __getattr__(self, ten: str):
        return getattr(self._session, ten)

    def close(self) -> None:
        pass


class _KhoLuuTruGia:
    def __init__(self) -> None:
        self.da_upload: dict[str, bytes] = {}

    def upload_file(self, *, file_obj, object_key: str, content_type: str) -> str:
        self.da_upload[object_key] = file_obj.read()
        return object_key

    def download_file(self, object_key: str) -> bytes:
        return self.da_upload[object_key]

    def create_download_url(self, object_key: str, expires_in: int | None = None) -> str:
        return f"https://r2.example/{object_key}"


class _RqJobGia:
    id = "rq-job-gia"


class _HangDoiGia:
    def __init__(self) -> None:
        self.da_enqueue: list[tuple] = []

    def enqueue(self, ham, *args, **kwargs):
        self.da_enqueue.append((ham, args, kwargs))
        return _RqJobGia()


def _user(db, email: str = "a@example.com") -> User:
    u = User(email=email, full_name="Người dùng", role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def _audio_job(db, user: User) -> AudioJob:
    job = AudioJob(user_id=user.id, title="Họp", status="done", source_object_key="audio/x.mp3")
    db.add(job)
    db.flush()
    return job


def _docx_bytes(text: str = "Bên A: {{ ten_ben_a }}") -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _template(db, user: User, *, status: str = "parsed") -> ContractTemplate:
    t = ContractTemplate(
        user_id=user.id, title="Mẫu", original_filename="a.docx",
        storage_object_key=f"templates/{user.id}/x/a.docx", status=status,
    )
    db.add(t)
    db.flush()
    return t


def _template_field(
    db,
    template: ContractTemplate,
    key: str,
    order: int = 0,
    *,
    detected_by: str = "jinja",
    vai_goi_y: str | None = None,
) -> TemplateField:
    f = TemplateField(
        template_id=template.id,
        field_key=key,
        label=key,
        field_type="text",
        detected_by=detected_by,
        vai_goi_y=vai_goi_y,
        order_index=order,
    )
    db.add(f)
    db.flush()
    return f


def _gan_fake(monkeypatch, kho=None, hang_doi=None):
    kho = kho or _KhoLuuTruGia()
    hang_doi = hang_doi or _HangDoiGia()
    monkeypatch.setattr(cfs, "get_storage_service", lambda: kho)
    monkeypatch.setattr(cfs, "get_queue", lambda: hang_doi)
    return kho, hang_doi


# ---------------------------------------------------------------------------
# tao_moi — ACL + enqueue
# ---------------------------------------------------------------------------


def test_tao_moi_thanh_cong_va_enqueue(db_session, monkeypatch):
    _, hang_doi = _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    _fact(db_session, job, "Bên A là Công ty ABC.")
    db_session.commit()

    resp = ContractFillService(db_session).tao_moi(
        user.id, template_id=template.id, source_type="audio_job", source_id=job.id
    )

    assert resp.status == "processing"
    assert len(hang_doi.da_enqueue) == 1
    ham, args, _ = hang_doi.da_enqueue[0]
    assert ham is fill_document_job
    assert args == (resp.id,)


def test_tao_moi_chua_tom_tat_thi_bao_loi_ro_rang(db_session, monkeypatch):
    """REGRESSION (đo được khi chạy thật): job đã transcribe nhưng CHƯA tóm tắt -> 0 fact.

    Trước bản vá, request này được nhận, `FieldMapper` trả mọi trường None (không cả gọi LLM)
    và màn HITL #2 hiện "Chưa tìm thấy trong cuộc họp" ở mọi dòng — thông điệp sai, khiến đi
    tìm lỗi ở `_kiem_tra_verbatim` trong khi lỗi nằm ở bước trước đó.
    """
    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    db_session.commit()

    with pytest.raises(BadRequestError) as loi:
        ContractFillService(db_session).tao_moi(
            user.id, template_id=template.id, source_type="audio_job", source_id=job.id
        )
    assert "Tóm tắt bằng AI" in str(loi.value)


def test_tao_moi_fact_chua_duyet_thi_bao_dung_nguyen_nhan(db_session, monkeypatch):
    """Có fact nhưng chưa duyệt cái nào — `fill_document_job` lọc `needs_review=False` nên
    vẫn ra tài liệu trống. Phải báo ĐÚNG nguyên nhân này, không báo nhầm 'chưa tóm tắt'."""
    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    _fact(db_session, job, "Ngân sách 200 triệu.", needs_review=True)
    db_session.commit()

    with pytest.raises(BadRequestError) as loi:
        ContractFillService(db_session).tao_moi(
            user.id, template_id=template.id, source_type="audio_job", source_id=job.id
        )
    assert "chưa mục nào được duyệt" in str(loi.value)


def test_tao_moi_nguon_meeting_bi_tu_choi(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    template = _template(db_session, user)
    db_session.commit()

    with pytest.raises(NotFoundError):
        ContractFillService(db_session).tao_moi(
            user.id, template_id=template.id, source_type="meeting", source_id=uuid.uuid4()
        )


def test_tao_moi_template_chua_parse_xong_bi_tu_choi(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user, status="uploaded")
    db_session.commit()

    with pytest.raises(BadRequestError):
        ContractFillService(db_session).tao_moi(
            user.id, template_id=template.id, source_type="audio_job", source_id=job.id
        )


def test_tao_moi_template_nguoi_khac_thi_404(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    a = _user(db_session, "a@example.com")
    b = _user(db_session, "b@example.com")
    job = _audio_job(db_session, b)
    template = _template(db_session, a)
    db_session.commit()

    with pytest.raises(NotFoundError):
        ContractFillService(db_session).tao_moi(
            b.id, template_id=template.id, source_type="audio_job", source_id=job.id
        )


def test_tao_moi_audio_job_nguoi_khac_thi_404(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    a = _user(db_session, "a@example.com")
    b = _user(db_session, "b@example.com")
    job = _audio_job(db_session, a)
    template = _template(db_session, b)
    db_session.commit()

    with pytest.raises(NotFoundError):
        ContractFillService(db_session).tao_moi(
            b.id, template_id=template.id, source_type="audio_job", source_id=job.id
        )


# ---------------------------------------------------------------------------
# fill_document_job — RQ entrypoint đầy đủ
# ---------------------------------------------------------------------------


def _fact(db, job: AudioJob, content: str, needs_review: bool = False) -> Fact:
    f = Fact(
        type="info", content=content, source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id, needs_review=needs_review,
    )
    db.add(f)
    db.flush()
    return f


def _segment(db, job: AudioJob, text: str) -> TranscriptSegment:
    s = TranscriptSegment(job_id=job.id, start_ms=0, end_ms=1000, text_raw=text, text_cleaned=text)
    db.add(s)
    db.flush()
    return s


def test_fill_document_job_thanh_cong_ghi_field_candidate_va_citation(db_session, monkeypatch):
    monkeypatch.setattr(cfs, "SessionLocal", lambda: _SessionKhongDong(db_session))
    kho, _ = _gan_fake(monkeypatch)

    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    _template_field(db_session, template, "ten_ben_a")
    fact = _fact(db_session, job, "Bên A là Công ty ABC.")
    seg = _segment(db_session, job, "Bên A là Công ty ABC.")
    db_session.add(
        Citation(
            claim_type=ClaimType.FACT.value, claim_id=fact.id,
            source_type=CitationSourceType.TRANSCRIPT_SEGMENT.value, source_id=seg.id,
            quote="Bên A là Công ty ABC.", start_ms=0, end_ms=1000,
        )
    )
    filled = FilledDocument(
        template_id=template.id, user_id=user.id, source_type="audio_job",
        source_id=job.id, status="processing",
    )
    db_session.add(filled)
    db_session.commit()

    monkeypatch.setattr(fm, "get_structured_llm", lambda schema, temperature=None: object())

    async def ainvoke_gia(llm, prompt, *, ten, so_lan_thu=2):
        return DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="ten_ben_a",
                    candidates=[
                        UngVienTruong(
                            raw_quote="Bên A là Công ty ABC",
                            normalized_value="Công ty ABC",
                            plausibility=0.9,
                            fact_ref="FACT_1",
                        )
                    ],
                )
            ]
        )

    monkeypatch.setattr(fm, "ainvoke_ket_qua", ainvoke_gia)

    fill_document_job(filled.id)

    updated = db_session.get(FilledDocument, filled.id)
    assert updated.status == "ready"
    field = db_session.query(FilledDocumentField).filter_by(filled_document_id=filled.id).one()
    assert field.value == "Công ty ABC"
    assert field.needs_review is False
    assert field.source_fact_id == fact.id
    assert len(field.candidates) == 1

    cits = db_session.query(Citation).filter_by(
        claim_type=ClaimType.TEMPLATE_FIELD.value, claim_id=field.id
    ).all()
    assert len(cits) == 1
    assert cits[0].quote == "Bên A là Công ty ABC."


def test_fill_document_job_fact_ref_sai_khong_persist_nguon_va_citation(
    db_session, monkeypatch
):
    monkeypatch.setattr(cfs, "SessionLocal", lambda: _SessionKhongDong(db_session))
    _gan_fake(monkeypatch)

    user = _user(db_session, "wrong-ref@example.com")
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    _template_field(db_session, template, "ngan_sach")
    fact_khai = _fact(db_session, job, "Bên A là Công ty ABC.")
    _fact(db_session, job, "Ngân sách được duyệt là 200 triệu đồng.")
    seg = _segment(db_session, job, "Nội dung transcript không chứa ngân sách.")
    db_session.add(
        Citation(
            claim_type=ClaimType.FACT.value,
            claim_id=fact_khai.id,
            source_type=CitationSourceType.TRANSCRIPT_SEGMENT.value,
            source_id=seg.id,
            quote="Bên A là Công ty ABC.",
            start_ms=0,
            end_ms=1000,
        )
    )
    filled = FilledDocument(
        template_id=template.id,
        user_id=user.id,
        source_type="audio_job",
        source_id=job.id,
        status="processing",
    )
    db_session.add(filled)
    db_session.commit()

    monkeypatch.setattr(fm, "get_structured_llm", lambda schema, temperature=None: object())

    async def ainvoke_gia(llm, prompt, *, ten, so_lan_thu=2):
        return DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="ngan_sach",
                    candidates=[
                        UngVienTruong(
                            raw_quote="Ngân sách được duyệt là 200 triệu đồng",
                            normalized_value="200.000.000 đồng",
                            plausibility=0.99,
                            fact_ref="FACT_1",
                        )
                    ],
                )
            ]
        )

    monkeypatch.setattr(fm, "ainvoke_ket_qua", ainvoke_gia)

    fill_document_job(filled.id)

    field = db_session.query(FilledDocumentField).filter_by(
        filled_document_id=filled.id
    ).one()
    assert field.value == "200.000.000 đồng"
    assert field.needs_review is True
    assert field.source_fact_id is None
    assert field.candidates[0].source_fact_id is None
    assert db_session.query(Citation).filter_by(
        claim_type=ClaimType.TEMPLATE_FIELD.value,
        claim_id=field.id,
    ).count() == 0


def test_fill_document_job_bo_qua_fact_chua_duyet(db_session, monkeypatch):
    """Fact bị Critic đánh dấu needs_review=True không được dùng làm nguồn điền."""
    monkeypatch.setattr(cfs, "SessionLocal", lambda: _SessionKhongDong(db_session))
    _gan_fake(monkeypatch)

    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    _template_field(db_session, template, "ten_ben_a")
    _fact(db_session, job, "Bên A là Công ty ABC.", needs_review=True)  # CHƯA duyệt
    filled = FilledDocument(
        template_id=template.id, user_id=user.id, source_type="audio_job",
        source_id=job.id, status="processing",
    )
    db_session.add(filled)
    db_session.commit()

    llm_da_goi = False

    def get_structured_llm_theo_doi(schema, temperature=None):
        nonlocal llm_da_goi
        llm_da_goi = True
        return object()

    monkeypatch.setattr(fm, "get_structured_llm", get_structured_llm_theo_doi)

    fill_document_job(filled.id)

    # Không fact nào đã duyệt -> dien_cac_truong trả rỗng ngay, KHÔNG gọi LLM (xem
    # test_khong_co_fact_thi_moi_truong_rong_khong_goi_llm ở test_field_mapper.py)
    assert llm_da_goi is False
    updated = db_session.get(FilledDocument, filled.id)
    assert updated.status == "ready"
    field = db_session.query(FilledDocumentField).filter_by(filled_document_id=filled.id).one()
    assert field.value is None
    assert field.needs_review is True


def test_fill_document_job_field_heuristic_luon_can_duyet(db_session, monkeypatch):
    monkeypatch.setattr(cfs, "SessionLocal", lambda: _SessionKhongDong(db_session))
    _gan_fake(monkeypatch)

    user = _user(db_session, "heuristic@example.com")
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    _template_field(
        db_session,
        template,
        "ten_ben_a",
        detected_by="heuristic",
    )
    _fact(db_session, job, "Bên A là Công ty ABC.")
    _segment(db_session, job, "Bên A là Công ty ABC.")
    filled = FilledDocument(
        template_id=template.id,
        user_id=user.id,
        source_type="audio_job",
        source_id=job.id,
        status="processing",
    )
    db_session.add(filled)
    db_session.commit()

    monkeypatch.setattr(fm, "get_structured_llm", lambda schema, temperature=None: object())

    async def ainvoke_gia(llm, prompt, *, ten, so_lan_thu=2):
        return DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="ten_ben_a",
                    candidates=[
                        UngVienTruong(
                            raw_quote="Bên A là Công ty ABC",
                            normalized_value="Công ty ABC",
                            plausibility=1.0,
                            fact_ref="FACT_1",
                        )
                    ],
                )
            ]
        )

    monkeypatch.setattr(fm, "ainvoke_ket_qua", ainvoke_gia)

    fill_document_job(filled.id)

    field = db_session.query(FilledDocumentField).filter_by(
        filled_document_id=filled.id
    ).one()
    assert field.value == "Công ty ABC"
    assert field.confidence == 1.0
    assert field.needs_review is True


def test_fill_document_job_meeting_dien_ten_ngay_va_bo_fact_chua_duyet(
    db_session, monkeypatch
):
    monkeypatch.setattr(cfs, "SessionLocal", lambda: _SessionKhongDong(db_session))
    storage, _ = _gan_fake(monkeypatch)

    host = _user(db_session, "host-minutes@example.com")
    host.full_name = "Nguyễn Văn An"
    member = _user(db_session, "member-minutes@example.com")
    member.full_name = "Trần Thị Bình"
    started_at = datetime(2026, 8, 17, 9, 30, tzinfo=UTC)
    meeting = Meeting(
        host_id=host.id,
        title="Họp kế hoạch quý",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
        started_at=started_at,
        ended_at=started_at + timedelta(minutes=75),
    )
    db_session.add(meeting)
    db_session.flush()
    db_session.add(
        MeetingParticipant(
            meeting_id=meeting.id,
            person_id=uuid.uuid4(),
            user_id=member.id,
            joined_at=started_at,
        )
    )
    db_session.add_all(
        [
            TranscriptSegment(
                meeting_id=meeting.id,
                start_ms=0,
                end_ms=1000,
                text_raw="Host mở đầu",
                speaker_label="SPEAKER_00",
                speaker_user_id=host.id,
            ),
            TranscriptSegment(
                meeting_id=meeting.id,
                start_ms=1000,
                end_ms=2000,
                text_raw="Bình phát biểu",
                speaker_label="SPEAKER_01",
                speaker_user_id=member.id,
            ),
            Fact(
                type="decision",
                content="Dùng phương án đã duyệt",
                source_type=FactSourceType.MEETING.value,
                source_id=meeting.id,
                needs_review=False,
            ),
            Fact(
                type="decision",
                content="Không được đưa vào biên bản",
                source_type=FactSourceType.MEETING.value,
                source_id=meeting.id,
                needs_review=True,
            ),
        ]
    )
    template = _template(db_session, host)
    template.document_type = DocumentType.MINUTES.value
    storage.da_upload[template.storage_object_key] = _docx_bytes(
        "{{ ds_nguoi_tham_du }} | {{ ngay_hop }} | {{ ds_quyet_dinh }}"
    )
    _template_field(db_session, template, "ds_nguoi_tham_du", order=0)
    _template_field(db_session, template, "ngay_hop", order=1)
    _template_field(db_session, template, "ds_quyet_dinh", order=2)
    filled = FilledDocument(
        template_id=template.id,
        user_id=host.id,
        source_type=FactSourceType.MEETING.value,
        source_id=meeting.id,
        status="processing",
    )
    db_session.add(filled)
    db_session.commit()

    fill_document_job(filled.id)

    updated = db_session.get(FilledDocument, filled.id)
    assert updated.status == "ready"
    field_rows = {
        field.template_field.field_key: field
        for field in db_session.query(FilledDocumentField)
        .filter_by(filled_document_id=filled.id)
        .all()
    }
    assert field_rows["ds_nguoi_tham_du"].value == (
        "- Host - Nguyễn Văn An\n- Member - Trần Thị Bình"
    )
    assert field_rows["ngay_hop"].value == "17/08/2026"
    assert field_rows["ds_quyet_dinh"].value == "- Dùng phương án đã duyệt"
    assert "Không được đưa vào biên bản" not in field_rows["ds_quyet_dinh"].value
    assert field_rows["ds_quyet_dinh"].needs_review is True

    # Fact do AI sinh vẫn phải qua HITL #2 trước khi xuất, dù resolver chọn đúng FactType.
    ContractFillService(db_session).cap_nhat_truong(
        host.id,
        filled.id,
        field_rows["ds_quyet_dinh"].id,
        value=field_rows["ds_quyet_dinh"].value,
    )

    ContractFillService(db_session).xuat_ban(host.id, filled.id)
    exported = db_session.get(FilledDocument, filled.id)
    doc = Document(BytesIO(storage.da_upload[exported.exported_object_key]))
    rendered = "\n".join(paragraph.text for paragraph in doc.paragraphs)
    assert "Host - Nguyễn Văn An" in rendered
    assert "Member - Trần Thị Bình" in rendered
    assert "17/08/2026" in rendered
    assert "Dùng phương án đã duyệt" in rendered
    assert "Không được đưa vào biên bản" not in rendered


def test_fill_document_job_heuristic_meeting_dien_overview_va_van_can_duyet(
    db_session, monkeypatch
):
    monkeypatch.setattr(cfs, "SessionLocal", lambda: _SessionKhongDong(db_session))
    _gan_fake(monkeypatch)

    host = _user(db_session, "host-purpose@example.com")
    meeting = Meeting(
        host_id=host.id,
        title="Họp mục đích",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
        overview="Thống nhất mục tiêu và kế hoạch phát hành quý ba.",
    )
    db_session.add(meeting)
    db_session.flush()
    template = _template(db_session, host)
    template.document_type = DocumentType.MINUTES.value
    _template_field(
        db_session,
        template,
        "muc_dich_chuong_trinh",
        detected_by="heuristic",
        vai_goi_y="muc_dich",
    )
    filled = FilledDocument(
        template_id=template.id,
        user_id=host.id,
        source_type=FactSourceType.MEETING.value,
        source_id=meeting.id,
        status="processing",
    )
    db_session.add(filled)
    db_session.commit()

    fill_document_job(filled.id)

    field = db_session.query(FilledDocumentField).filter_by(
        filled_document_id=filled.id
    ).one()
    assert field.value == "Thống nhất mục tiêu và kế hoạch phát hành quý ba."
    assert field.needs_review is True
    response = ContractFillService(db_session).lay_chi_tiet_cua_toi(host.id, filled.id)
    assert response.fields[0].vai_goi_y == "muc_dich"
    assert response.fields[0].co_vai is True


# ---------------------------------------------------------------------------
# cap_nhat_truong (PATCH — HITL #2)
# ---------------------------------------------------------------------------


def test_cap_nhat_truong_sua_tay(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "ten_ben_a")
    filled = FilledDocument(
        template_id=template.id, user_id=user.id, source_type="audio_job",
        source_id=job.id, status="ready",
    )
    db_session.add(filled)
    db_session.flush()
    field = FilledDocumentField(
        filled_document_id=filled.id, template_field_id=tf.id, value="A",
        confidence=0.0, needs_review=True,
    )
    db_session.add(field)
    db_session.commit()

    resp = ContractFillService(db_session).cap_nhat_truong(
        user.id, filled.id, field.id, value="B"
    )

    assert resp.value == "B"
    assert resp.needs_review is False
    assert resp.detected_by == "jinja"
    assert resp.edited_by_user is True


def test_cap_nhat_truong_xac_nhan_nguyen_gia_tri_khong_danh_dau_sua_tay(
    db_session, monkeypatch
):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "muc_dich")
    filled = FilledDocument(
        template_id=template.id,
        user_id=user.id,
        source_type="audio_job",
        source_id=job.id,
        status="ready",
    )
    db_session.add(filled)
    db_session.flush()
    field = FilledDocumentField(
        filled_document_id=filled.id,
        template_field_id=tf.id,
        value="Đánh giá tiến độ P-034",
        confidence=1.0,
        needs_review=True,
        edited_by_user=False,
    )
    db_session.add(field)
    db_session.commit()

    response = ContractFillService(db_session).cap_nhat_truong(
        user.id,
        filled.id,
        field.id,
        value="Đánh giá tiến độ P-034",
    )

    assert response.value == "Đánh giá tiến độ P-034"
    assert response.needs_review is False
    assert response.edited_by_user is False


def test_bypass_stt_khong_duyet_field_fill(db_session, monkeypatch):
    from src.services import voice_service

    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    segment = TranscriptSegment(
        job_id=job.id,
        start_ms=0,
        end_ms=1000,
        text_raw="Nội dung",
        confidence=None,
    )
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "muc_dich")
    filled = FilledDocument(
        template_id=template.id,
        user_id=user.id,
        source_type="audio_job",
        source_id=job.id,
        status="ready",
    )
    db_session.add_all([segment, filled])
    db_session.flush()
    field = FilledDocumentField(
        filled_document_id=filled.id,
        template_field_id=tf.id,
        value="Đánh giá tiến độ P-034",
        confidence=1.0,
        needs_review=True,
    )
    db_session.add(field)
    db_session.commit()

    voice_service.bo_qua_do_tin_cay_stt(db_session, user.id, job.id)

    db_session.refresh(field)
    assert field.needs_review is True


def test_cap_nhat_truong_field_khong_thuoc_filled_document_thi_404(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "a")
    filled1 = FilledDocument(template_id=template.id, user_id=user.id, source_type="audio_job", source_id=job.id, status="ready")
    filled2 = FilledDocument(template_id=template.id, user_id=user.id, source_type="audio_job", source_id=job.id, status="ready")
    db_session.add_all([filled1, filled2])
    db_session.flush()
    field_cua_filled1 = FilledDocumentField(filled_document_id=filled1.id, template_field_id=tf.id, needs_review=True)
    db_session.add(field_cua_filled1)
    db_session.commit()

    with pytest.raises(NotFoundError):
        ContractFillService(db_session).cap_nhat_truong(
            user.id, filled2.id, field_cua_filled1.id, value="x"
        )


# ---------------------------------------------------------------------------
# xuat_ban — gate needs_review + watermark
# ---------------------------------------------------------------------------


def _filled_voi_field(db, user, job, template, tf, *, value, needs_review):
    filled = FilledDocument(template_id=template.id, user_id=user.id, source_type="audio_job", source_id=job.id, status="ready")
    db.add(filled)
    db.flush()
    field = FilledDocumentField(
        filled_document_id=filled.id, template_field_id=tf.id, value=value,
        confidence=1.0 if value else 0.0, needs_review=needs_review,
    )
    db.add(field)
    db.commit()
    return filled


def test_xuat_ban_con_needs_review_thi_409(db_session, monkeypatch):
    kho, _ = _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "ten_ben_a")
    kho.da_upload[template.storage_object_key] = _docx_bytes("{{ ten_ben_a }}")
    filled = _filled_voi_field(db_session, user, job, template, tf, value=None, needs_review=True)

    with pytest.raises(ConflictError):
        ContractFillService(db_session).xuat_ban(user.id, filled.id)


def test_xuat_ban_du_dieu_kien_thi_thanh_cong_khong_watermark(db_session, monkeypatch):
    kho, _ = _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "ten_ben_a")
    kho.da_upload[template.storage_object_key] = _docx_bytes("{{ ten_ben_a }}")
    filled = _filled_voi_field(
        db_session, user, job, template, tf, value="Công ty ABC", needs_review=False
    )

    resp = ContractFillService(db_session).xuat_ban(user.id, filled.id)

    assert resp.url.endswith(f"filled/{filled.id}.docx")
    updated = db_session.get(FilledDocument, filled.id)
    assert updated.status == "exported"
    assert updated.exported_format == "docx"

    doc = Document(BytesIO(kho.da_upload[updated.exported_object_key]))
    assert doc.paragraphs[0].text == "Công ty ABC"


def test_xuat_ban_nhap_co_watermark_va_placeholder(db_session, monkeypatch):
    kho, _ = _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "ten_ben_a")
    kho.da_upload[template.storage_object_key] = _docx_bytes("{{ ten_ben_a }}")
    filled = _filled_voi_field(db_session, user, job, template, tf, value=None, needs_review=True)

    resp = ContractFillService(db_session).xuat_ban(user.id, filled.id, allow_draft=True)

    assert resp is not None
    updated = db_session.get(FilledDocument, filled.id)
    doc = Document(BytesIO(kho.da_upload[updated.exported_object_key]))
    assert doc.paragraphs[0].text == "BẢN NHÁP — DRAFT"
    assert doc.paragraphs[1].text == "[CẦN ĐIỀN]"


def test_download_truoc_khi_export_thi_bad_request(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    job = _audio_job(db_session, user)
    template = _template(db_session, user)
    tf = _template_field(db_session, template, "a")
    filled = _filled_voi_field(db_session, user, job, template, tf, value="x", needs_review=False)

    with pytest.raises(BadRequestError):
        ContractFillService(db_session).lay_url_tai_ve(user.id, filled.id)
