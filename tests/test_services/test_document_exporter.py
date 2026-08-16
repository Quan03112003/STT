"""Kiểm `DocumentExporter.xuat_docx` — render Jinja2 thật + watermark "BẢN NHÁP — DRAFT".

Dùng file `.docx` dựng tay bằng python-docx, không mock docxtpl — đây là đúng thư viện thật
sẽ chạy trong `contract_fill_service.py`.
"""

from io import BytesIO

from docx import Document

from src.services.document_exporter import _DRAFT_TEXT, DocumentExporter


def _docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _doc_text(docx_bytes: bytes) -> list[str]:
    return [p.text for p in Document(BytesIO(docx_bytes)).paragraphs]


def test_render_dien_dung_gia_tri() -> None:
    data = _docx_bytes("Bên A: {{ ten_ben_a }}, số tiền {{ so_tien }}")
    out = DocumentExporter().xuat_docx(
        data, {"ten_ben_a": "Công ty ABC", "so_tien": "200 triệu"}, la_ban_nhap=False
    )
    assert _doc_text(out) == ["Bên A: Công ty ABC, số tiền 200 triệu"]


def test_khong_ban_nhap_thi_khong_co_watermark() -> None:
    data = _docx_bytes("{{ x }}")
    out = DocumentExporter().xuat_docx(data, {"x": "1"}, la_ban_nhap=False)
    assert _DRAFT_TEXT not in _doc_text(out)


def test_ban_nhap_thi_chen_watermark_dau_van_ban() -> None:
    data = _docx_bytes("{{ x }}")
    out = DocumentExporter().xuat_docx(data, {"x": "1"}, la_ban_nhap=True)
    doan = _doc_text(out)
    assert doan[0] == _DRAFT_TEXT
    assert doan[1] == "1"


def test_truong_thieu_gia_tri_dien_rong_khong_loi() -> None:
    data = _docx_bytes("A: {{ a }}, B: {{ b }}")
    out = DocumentExporter().xuat_docx(data, {"a": "có giá trị", "b": ""}, la_ban_nhap=False)
    assert _doc_text(out) == ["A: có giá trị, B: "]


def test_placeholder_can_dien_khi_xuat_ban_nhap() -> None:
    data = _docx_bytes("Mã số thuế: {{ mst }}")
    out = DocumentExporter().xuat_docx(data, {"mst": "[CẦN ĐIỀN]"}, la_ban_nhap=True)
    doan = _doc_text(out)
    assert doan[0] == _DRAFT_TEXT
    assert doan[1] == "Mã số thuế: [CẦN ĐIỀN]"
