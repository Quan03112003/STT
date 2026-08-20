"""Kiểm `ContractTemplateService` (CRUD + ACL) và `parse_template_job` (RQ entrypoint).

Upload R2 thật và enqueue RQ thật không chạy trong test — monkeypatch `get_storage_service`/
`get_queue` ở đúng ranh giới đó (cùng cách `test_voice_service_transcript.py` monkeypatch
`_thu_tai_pcm_goc`), giữ nguyên toàn bộ logic thật của service (ACL, DB write, đối chiếu).
"""

import zipfile
from io import BytesIO

import pytest
from docx import Document

from src.agents.nodes import template_parser as tp
from src.core.exceptions import BadRequestError, NotFoundError
from src.db.enums import ContractTemplateStatus, UserRole
from src.db.models import ContractTemplate, TemplateField, User
from src.services import contract_template_service as cts
from src.services.contract_template_service import ContractTemplateService, parse_template_job


class _KhoLuuTruGia:
    """Fake StorageService — không đụng R2 thật."""

    def __init__(self) -> None:
        self.da_upload: dict[str, bytes] = {}
        self.da_xoa: list[str] = []

    def upload_file(self, *, file_obj, object_key: str, content_type: str) -> str:
        self.da_upload[object_key] = file_obj.read()
        return object_key

    def download_file(self, object_key: str) -> bytes:
        return self.da_upload[object_key]

    def delete_file(self, object_key: str) -> None:
        self.da_xoa.append(object_key)


class _SessionKhongDong:
    """Bọc quanh session thật của fixture `db_session`, biến `.close()` thành no-op.

    `parse_template_job` tự mở/đóng session riêng (đúng thiết kế thật của RQ worker) — nếu
    monkeypatch `SessionLocal` trả thẳng `db_session`, lệnh `db.close()` trong `finally` của
    job sẽ đóng LUÔN session của fixture, làm mọi assertion sau đó trong cùng test vỡ.
    """

    def __init__(self, session) -> None:
        self._session = session

    def __getattr__(self, ten: str):
        return getattr(self._session, ten)

    def close(self) -> None:
        pass


class _RqJobGia:
    id = "rq-job-gia"


class _HangDoiGia:
    """Fake RQ Queue — không đụng Redis thật."""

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


def _docx_bytes(text: str = "Bên A: {{ ten_ben_a }}") -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _ooxml_bytes(main_content_type: str) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Override PartName="/word/document.xml" '
                f'ContentType="{main_content_type}"/>'
                "</Types>"
            ),
        )
    return buf.getvalue()


def _gan_fake(monkeypatch, kho=None, hang_doi=None):
    kho = kho or _KhoLuuTruGia()
    hang_doi = hang_doi or _HangDoiGia()
    monkeypatch.setattr(cts, "get_storage_service", lambda: kho)
    monkeypatch.setattr(cts, "get_queue", lambda: hang_doi)
    return kho, hang_doi


def test_loai_file_thuc_te_nhan_dien_docx_ooxml_khac_va_file_khong_hop_le():
    theme_manager = _ooxml_bytes(
        "application/vnd.openxmlformats-officedocument.themeManager+xml"
    )

    assert cts._loai_file_thuc_te(_docx_bytes()) == "docx"
    assert cts._loai_file_thuc_te(theme_manager) == "ooxml_khac"
    assert cts._loai_file_thuc_te(b"%PDF-1.7") == "khong_phai_ooxml"
    assert cts._loai_file_thuc_te(b"\xd0\xcf\x11\xe0...") == "khong_phai_ooxml"


@pytest.mark.parametrize(
    ("file_data", "expected_message"),
    [
        (
            _ooxml_bytes(cts._DOTX_MAIN),
            "Đây là file mẫu Word (.dotx). Mở bằng Word rồi 'Lưu thành' định dạng "
            "Word Document (.docx).",
        ),
        (
            _ooxml_bytes(
                "application/vnd.openxmlformats-officedocument.themeManager+xml"
            ),
            "File này không phải văn bản Word. Nếu bạn đổi tên một file khác thành "
            ".docx thì mở bằng Word và lưu lại đúng định dạng.",
        ),
        (
            b"%PDF-1.7",
            "File không đọc được như .docx. Có thể là .doc đời cũ hoặc file đã hỏng "
            "— mở bằng Word rồi lưu lại thành .docx.",
        ),
        (
            b"\xd0\xcf\x11\xe0...",
            "File không đọc được như .docx. Có thể là .doc đời cũ hoặc file đã hỏng "
            "— mở bằng Word rồi lưu lại thành .docx.",
        ),
    ],
)
def test_kiem_tra_file_tu_choi_sai_loai_voi_huong_dan_ro_rang(
    db_session, file_data, expected_message
):
    with pytest.raises(BadRequestError) as exc_info:
        ContractTemplateService(db_session)._kiem_tra_file(file_data, "mau.docx")
    assert exc_info.value.message == expected_message


def test_kiem_tra_file_cho_docx_that_di_qua(db_session):
    ContractTemplateService(db_session)._kiem_tra_file(_docx_bytes(), "mau.docx")


def test_tao_moi_upload_va_enqueue(db_session, monkeypatch):
    kho, hang_doi = _gan_fake(monkeypatch)
    user = _user(db_session)
    db_session.commit()

    resp = ContractTemplateService(db_session).tao_moi(
        user.id, file_data=_docx_bytes(), filename="hop_dong.docx", title="Hợp đồng ABC"
    )

    assert resp.title == "Hợp đồng ABC"
    assert resp.status == ContractTemplateStatus.UPLOADED
    assert resp.fields == []
    assert len(kho.da_upload) == 1
    object_key = next(iter(kho.da_upload))
    assert object_key.startswith(f"templates/{user.id}/{resp.id}/")
    assert len(hang_doi.da_enqueue) == 1
    ham, args, _ = hang_doi.da_enqueue[0]
    assert ham is parse_template_job
    assert args == (resp.id,)


def test_tao_moi_khong_phai_docx_thi_bad_request(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    db_session.commit()

    with pytest.raises(BadRequestError):
        ContractTemplateService(db_session).tao_moi(
            user.id, file_data=b"khong phai docx", filename="mau.txt", title=None
        )


def test_tao_moi_ooxml_khac_khong_upload_len_storage(db_session, monkeypatch):
    kho, hang_doi = _gan_fake(monkeypatch)
    user = _user(db_session, "invalid-ooxml@example.com")
    db_session.commit()
    theme_manager = _ooxml_bytes(
        "application/vnd.openxmlformats-officedocument.themeManager+xml"
    )

    with pytest.raises(BadRequestError, match="không phải văn bản Word"):
        ContractTemplateService(db_session).tao_moi(
            user.id,
            file_data=theme_manager,
            filename="theme-manager.docx",
            title=None,
        )

    assert kho.da_upload == {}
    assert hang_doi.da_enqueue == []


def test_tao_moi_khong_co_title_thi_dung_ten_file(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    user = _user(db_session)
    db_session.commit()

    resp = ContractTemplateService(db_session).tao_moi(
        user.id, file_data=_docx_bytes(), filename="mau_hop_dong_dich_vu.docx", title=None
    )

    assert resp.title == "mau_hop_dong_dich_vu"


def test_danh_sach_cua_toi_chi_thay_mau_cua_minh(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    a = _user(db_session, "a@example.com")
    b = _user(db_session, "b@example.com")
    db_session.commit()

    service = ContractTemplateService(db_session)
    service.tao_moi(a.id, file_data=_docx_bytes(), filename="a.docx", title=None)
    service.tao_moi(b.id, file_data=_docx_bytes(), filename="b.docx", title=None)

    danh_sach_a = service.danh_sach_cua_toi(a.id)
    assert len(danh_sach_a) == 1
    assert danh_sach_a[0].original_filename == "a.docx"


def test_lay_chi_tiet_nguoi_khac_thi_404(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    a = _user(db_session, "a@example.com")
    b = _user(db_session, "b@example.com")
    db_session.commit()

    service = ContractTemplateService(db_session)
    resp = service.tao_moi(a.id, file_data=_docx_bytes(), filename="a.docx", title=None)

    with pytest.raises(NotFoundError):
        service.lay_chi_tiet_cua_toi(b.id, resp.id)


def test_lay_chi_tiet_id_bia_thi_404(db_session, monkeypatch):
    import uuid

    _gan_fake(monkeypatch)
    user = _user(db_session)
    db_session.commit()

    with pytest.raises(NotFoundError):
        ContractTemplateService(db_session).lay_chi_tiet_cua_toi(user.id, uuid.uuid4())


def test_lay_chi_tiet_kem_fields_da_parse(db_session, monkeypatch):
    kho, _ = _gan_fake(monkeypatch)
    user = _user(db_session)
    db_session.commit()
    resp = ContractTemplateService(db_session).tao_moi(
        user.id, file_data=_docx_bytes(), filename="a.docx", title=None
    )
    db_session.add(
        TemplateField(
            template_id=resp.id, field_key="ten_ben_a", label="Tên bên A",
            field_type="text", order_index=0,
        )
    )
    db_session.commit()

    chi_tiet = ContractTemplateService(db_session).lay_chi_tiet_cua_toi(user.id, resp.id)

    assert len(chi_tiet.fields) == 1
    assert chi_tiet.fields[0].field_key == "ten_ben_a"
    assert chi_tiet.fields[0].detected_by == "jinja"


def test_xoa_xoa_ca_r2_lan_db_va_cascade_fields(db_session, monkeypatch):
    kho, _ = _gan_fake(monkeypatch)
    user = _user(db_session)
    db_session.commit()
    resp = ContractTemplateService(db_session).tao_moi(
        user.id, file_data=_docx_bytes(), filename="a.docx", title=None
    )
    db_session.add(
        TemplateField(
            template_id=resp.id, field_key="x", label="X", field_type="text", order_index=0
        )
    )
    db_session.commit()

    ContractTemplateService(db_session).xoa(user.id, resp.id)

    assert db_session.get(ContractTemplate, resp.id) is None
    assert db_session.query(TemplateField).filter_by(template_id=resp.id).count() == 0
    assert len(kho.da_xoa) == 1


def test_xoa_nguoi_khac_thi_404(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    a = _user(db_session, "a@example.com")
    b = _user(db_session, "b@example.com")
    db_session.commit()
    resp = ContractTemplateService(db_session).tao_moi(
        a.id, file_data=_docx_bytes(), filename="a.docx", title=None
    )

    with pytest.raises(NotFoundError):
        ContractTemplateService(db_session).xoa(b.id, resp.id)


# ---------------------------------------------------------------------------
# parse_template_job — RQ entrypoint
# ---------------------------------------------------------------------------


async def _llm_gia_that(llm, prompt, *, ten, so_lan_thu=2):
    return tp.DanhSachTruongDuDoan(
        fields=[tp.TruongDuDoan(field_key="ten_ben_a", label="Tên bên A", field_type="text")]
    )


def test_parse_template_job_thanh_cong_ghi_fields_va_status_parsed(db_session, monkeypatch):
    kho, _ = _gan_fake(monkeypatch)
    monkeypatch.setattr(cts, "SessionLocal", lambda: _SessionKhongDong(db_session))
    monkeypatch.setattr(tp, "get_structured_llm", lambda schema, temperature=None: object())
    monkeypatch.setattr(tp, "ainvoke_ket_qua", _llm_gia_that)

    user = _user(db_session)
    db_session.commit()
    resp = ContractTemplateService(db_session).tao_moi(
        user.id, file_data=_docx_bytes("{{ ten_ben_a }}"), filename="a.docx", title=None
    )
    db_session.commit()

    parse_template_job(resp.id)

    template = db_session.get(ContractTemplate, resp.id)
    assert template.status == ContractTemplateStatus.PARSED
    assert template.error_message is None
    fields = db_session.query(TemplateField).filter_by(template_id=resp.id).all()
    assert len(fields) == 1
    assert fields[0].field_key == "ten_ben_a"
    assert fields[0].label == "Tên bên A"
    assert fields[0].detected_by == "jinja"


def test_parse_template_job_heuristic_ghi_dung_nguon(db_session, monkeypatch):
    _gan_fake(monkeypatch)
    monkeypatch.setattr(cts, "SessionLocal", lambda: _SessionKhongDong(db_session))
    monkeypatch.setattr(
        tp,
        "get_settings",
        lambda: type("SettingsGia", (), {"enable_heuristic_template_parse": True})(),
    )
    monkeypatch.setattr(tp, "get_structured_llm", lambda schema, temperature=None: object())

    async def ainvoke_heuristic(llm, prompt, *, ten, so_lan_thu=2):
        return tp.DanhSachTruongSuyDoan(
            fields=[
                tp.TruongSuyDoan(
                    index=0,
                    is_placeholder=True,
                    field_key="Họ và tên",
                    label="Họ và tên",
                    vai_goi_y="nguoi_tham_du",
                )
            ]
        )

    monkeypatch.setattr(tp, "ainvoke_ket_qua", ainvoke_heuristic)

    user = _user(db_session, "heuristic-template@example.com")
    db_session.commit()
    response = ContractTemplateService(db_session).tao_moi(
        user.id,
        file_data=_docx_bytes("Họ và tên: _____"),
        filename="heuristic.docx",
        title=None,
    )
    db_session.commit()

    parse_template_job(response.id)

    field = db_session.query(TemplateField).filter_by(template_id=response.id).one()
    assert field.field_key == "ho_va_ten"
    assert field.detected_by == "heuristic"
    assert field.vai_goi_y == "nguoi_tham_du"


def test_parse_template_job_r2_loi_thi_status_failed(db_session, monkeypatch):
    kho, _ = _gan_fake(monkeypatch)
    monkeypatch.setattr(cts, "SessionLocal", lambda: _SessionKhongDong(db_session))

    user = _user(db_session)
    db_session.commit()
    resp = ContractTemplateService(db_session).tao_moi(
        user.id, file_data=_docx_bytes(), filename="a.docx", title=None
    )
    db_session.commit()

    # Xoá dữ liệu fake trong "R2" -> download_file ném KeyError khi worker chạy.
    kho.da_upload.clear()

    parse_template_job(resp.id)

    template = db_session.get(ContractTemplate, resp.id)
    assert template.status == ContractTemplateStatus.FAILED
    assert template.error_message == (
        "Không đọc được nội dung mẫu .docx. File có thể hỏng hoặc sai định dạng."
    )


def test_parse_template_job_khong_ton_tai_template_thi_bo_qua(db_session, monkeypatch):
    import uuid

    _gan_fake(monkeypatch)
    monkeypatch.setattr(cts, "SessionLocal", lambda: _SessionKhongDong(db_session))

    parse_template_job(uuid.uuid4())  # không raise, chỉ log lỗi
