"""Test cho `doc_to_docx` + nhánh nhận `.doc` trong luồng upload mẫu.

KHÔNG gọi LibreOffice/Word/Modal thật ở đây: test phải chạy được trên máy CI không cài
Office, và một lần chuyển thật mất vài giây. Phần được kiểm là LOGIC quanh bộ chuyển — nhận
diện đúng định dạng, chọn đúng nhánh, đổi tên file, và báo lỗi rõ khi không chuyển được.
"""

from __future__ import annotations

import uuid
from io import BytesIO

import pytest
from docx import Document

from src.core.exceptions import BadRequestError
from src.services import doc_to_docx
from src.services.contract_template_service import ContractTemplateService
from src.services.doc_to_docx import la_doc_doi_cu

_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _docx_bytes() -> bytes:
    doc = Document()
    doc.add_paragraph("Biên bản họp")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------- nhận diện


def test_la_doc_doi_cu_nhan_dung_chu_ky_ole2():
    assert la_doc_doi_cu(_OLE2 + b"phan con lai cua file") is True


def test_la_doc_doi_cu_tu_choi_docx_that():
    # `.docx` là file zip -> bắt đầu bằng "PK", không phải OLE2.
    assert la_doc_doi_cu(_docx_bytes()) is False


def test_la_doc_doi_cu_tu_choi_file_rong_va_file_ngan():
    """File ngắn hơn 8 byte không được làm sập phép so sánh — `data[:8]` cắt ngắn là hợp lệ."""
    assert la_doc_doi_cu(b"") is False
    assert la_doc_doi_cu(_OLE2[:4]) is False


def test_la_doc_doi_cu_khong_nhin_duoi_ten_file():
    """Nhận theo NỘI DUNG: `.docx` đổi tên thành `.doc` vẫn phải bị coi là docx.

    Đây chính là ca lỗi mà thông báo cũ nói tới ("đổi tên một file khác thành .docx").
    """
    assert la_doc_doi_cu(_docx_bytes()) is False


# --------------------------------------------------------------- chọn nhánh


def test_bo_chuyen_kha_dung_tra_none_khi_khong_co_gi(monkeypatch):
    monkeypatch.setattr(doc_to_docx, "_co_modal", lambda: False)
    monkeypatch.setattr(doc_to_docx, "_tim_soffice", lambda: None)
    monkeypatch.setattr(doc_to_docx, "_co_word", lambda: False)
    assert doc_to_docx.bo_chuyen_kha_dung() is None


def test_bo_chuyen_uu_tien_modal_hon_libreoffice(monkeypatch):
    monkeypatch.setattr(doc_to_docx, "_co_modal", lambda: True)
    monkeypatch.setattr(doc_to_docx, "_tim_soffice", lambda: "/usr/bin/soffice")
    assert doc_to_docx.bo_chuyen_kha_dung() == "modal"


def test_chuyen_doc_lui_ve_libreoffice_khi_modal_hong(monkeypatch):
    """Modal lỗi tạm thời không được làm hỏng cả lần upload nếu máy có LibreOffice."""
    monkeypatch.setattr(doc_to_docx, "_co_modal", lambda: True)
    monkeypatch.setattr(doc_to_docx, "_bang_modal", lambda _: None)
    monkeypatch.setattr(doc_to_docx, "_tim_soffice", lambda: "/usr/bin/soffice")
    monkeypatch.setattr(
        doc_to_docx, "_bang_libreoffice", lambda _soffice, _data: b"da chuyen"
    )
    assert doc_to_docx.chuyen_doc_sang_docx(_OLE2) == b"da chuyen"


def test_chuyen_doc_tra_none_khi_khong_co_bo_chuyen(monkeypatch):
    monkeypatch.setattr(doc_to_docx, "_co_modal", lambda: False)
    monkeypatch.setattr(doc_to_docx, "_tim_soffice", lambda: None)
    monkeypatch.setattr(doc_to_docx, "_co_word", lambda: False)
    assert doc_to_docx.chuyen_doc_sang_docx(_OLE2) is None


# ------------------------------------------------- nối vào luồng upload mẫu


def test_chuyen_doc_neu_can_giu_nguyen_docx(monkeypatch):
    """`.docx` không được đi qua bộ chuyển — chuyển thừa là một lần dàn lại trang vô cớ."""
    goi = []
    monkeypatch.setattr(
        "src.services.contract_template_service.chuyen_doc_sang_docx",
        lambda data: goi.append(data),
    )
    goc = _docx_bytes()
    data, ten = ContractTemplateService._chuyen_doc_neu_can(goc, "mau.docx")
    assert data == goc
    assert ten == "mau.docx"
    assert goi == []


def test_chuyen_doc_neu_can_doi_ca_bytes_lan_duoi_ten(monkeypatch):
    """Đuôi tên phải đổi theo: nó thành object key trên R2, để `.doc` thì ruột docx mà tên
    doc — đúng cái bẫy khiến Word báo "File này không phải văn bản Word"."""
    da_chuyen = _docx_bytes()
    monkeypatch.setattr(
        "src.services.contract_template_service.chuyen_doc_sang_docx",
        lambda _data: da_chuyen,
    )
    data, ten = ContractTemplateService._chuyen_doc_neu_can(_OLE2 + b"...", "Bien ban.doc")
    assert data == da_chuyen
    assert ten == "Bien ban.docx"


def test_chuyen_doc_neu_can_bao_loi_ro_khi_khong_chuyen_duoc(monkeypatch):
    monkeypatch.setattr(
        "src.services.contract_template_service.chuyen_doc_sang_docx",
        lambda _data: None,
    )
    with pytest.raises(BadRequestError) as exc_info:
        ContractTemplateService._chuyen_doc_neu_can(_OLE2 + b"...", "mau.doc")
    # Thông báo phải nói được HAI điều: vì sao hỏng, và người dùng làm gì tiếp.
    assert ".doc" in exc_info.value.message
    assert ".docx" in exc_info.value.message


def test_tao_moi_nhan_doc_va_giu_ten_goc(db_session, monkeypatch):
    """Upload `.doc` đi hết luồng: chuyển -> kiểm tra -> lên R2 -> enqueue.

    `original_filename` phải giữ tên `.doc` người dùng đã chọn, không phải tên sau khi chuyển
    — hiện tên lạ lên giao diện thì họ không nhận ra file mình vừa tải.
    """
    from tests.test_services.test_contract_template_service import _gan_fake, _user

    kho, hang_doi = _gan_fake(monkeypatch)
    user = _user(db_session, f"doc-{uuid.uuid4().hex[:8]}@example.com")
    db_session.commit()

    monkeypatch.setattr(
        "src.services.contract_template_service.chuyen_doc_sang_docx",
        lambda _data: _docx_bytes(),
    )

    resp = ContractTemplateService(db_session).tao_moi(
        user.id,
        file_data=_OLE2 + b"noi dung .doc doi cu",
        filename="Bien ban hop.doc",
        title=None,
    )

    assert resp.status.value == "uploaded"
    assert resp.original_filename == "Bien ban hop.doc"
    # Object key phải mang đuôi `.docx` vì ruột đã là docx.
    object_key = next(iter(kho.da_upload))
    assert object_key.endswith(".docx")
    assert len(hang_doi.da_enqueue) == 1


def test_tao_moi_doc_khong_chuyen_duoc_thi_khong_dung_toi_storage(db_session, monkeypatch):
    """Hỏng ở bước chuyển thì KHÔNG được để lại rác trên R2 hay record dở dang trong DB."""
    from tests.test_services.test_contract_template_service import _gan_fake, _user

    kho, hang_doi = _gan_fake(monkeypatch)
    user = _user(db_session, f"docfail-{uuid.uuid4().hex[:8]}@example.com")
    db_session.commit()

    monkeypatch.setattr(
        "src.services.contract_template_service.chuyen_doc_sang_docx",
        lambda _data: None,
    )

    with pytest.raises(BadRequestError):
        ContractTemplateService(db_session).tao_moi(
            user.id, file_data=_OLE2 + b"hong", filename="mau.doc", title=None
        )

    assert kho.da_upload == {} or len(kho.da_upload) == 0
    assert hang_doi.da_enqueue == []
