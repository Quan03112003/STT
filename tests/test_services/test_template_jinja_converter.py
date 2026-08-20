"""Mẫu heuristic phải xuất được ra `.docx` — hồi quy cho lỗi đo 2026-08-19.

Lỗi gốc: `DocumentExporter` render bằng Jinja2, mẫu heuristic chỉ có dấu chấm nên
`render()` trả lại file y nguyên và MỌI giá trị đã điền bị bỏ im lặng.
"""

from io import BytesIO

from docx import Document

from src.agents.nodes.placeholder_scanner import PlaceholderScanner
from src.services.document_exporter import DocumentExporter
from src.services.template_jinja_converter import chuyen_sang_jinja, khoa_ban_jinja


def _van_ban(docx_bytes: bytes) -> str:
    return "\n".join(p.text for p in Document(BytesIO(docx_bytes)).paragraphs)


def _mau(dung_nhieu_run: bool = False) -> bytes:
    doc = Document()
    doc.add_paragraph("Tên công ty: …………………………")
    doc.add_paragraph("Mục đích, chương trình và nội dung họp:")
    doc.add_paragraph("………………………………………")
    doan = doc.add_paragraph()
    doan.add_run("Thành viên có mặt: ")
    if dung_nhieu_run:
        for _ in range(4):
            doan.add_run("…")
    else:
        doan.add_run("…………")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _keys(docx_bytes: bytes) -> dict[int, str]:
    ten = ["ten_cong_ty", "muc_dich_chuong_trinh", "thanh_vien_co_mat"]
    return dict(enumerate(ten[: len(PlaceholderScanner().quet(docx_bytes))]))


def test_mau_heuristic_chua_chuyen_thi_xuat_ra_file_trong():
    """Ca lỗi gốc: render thẳng mẫu heuristic -> giá trị biến mất."""
    mau = _mau()
    ra = DocumentExporter().xuat_docx(mau, {"ten_cong_ty": "Goon_30m"}, la_ban_nhap=False)
    assert "Goon_30m" not in _van_ban(ra)
    assert "…" in _van_ban(ra)


def test_chuyen_sang_jinja_roi_xuat_thi_co_gia_tri():
    mau = _mau()
    ban_jinja = chuyen_sang_jinja(mau, _keys(mau))
    assert ban_jinja is not None
    assert "{{ten_cong_ty}}" in _van_ban(ban_jinja)

    ra = DocumentExporter().xuat_docx(
        ban_jinja,
        {
            "ten_cong_ty": "Goon_30m",
            "muc_dich_chuong_trinh": "Buổi họp demo agent team",
            "thanh_vien_co_mat": "Anh Goon, Các thành viên AI Thực chiến",
        },
        la_ban_nhap=False,
    )
    van_ban = _van_ban(ra)
    assert "Goon_30m" in van_ban
    assert "Buổi họp demo agent team" in van_ban
    assert "Anh Goon" in van_ban
    assert "…" not in van_ban


def test_o_bi_word_xe_thanh_nhieu_run_van_thay_dung():
    """Word xẻ run liên tục; ghi phải xuyên run, không được bỏ sót hay nhân bản."""
    mau = _mau(dung_nhieu_run=True)
    ban_jinja = chuyen_sang_jinja(mau, _keys(mau))
    assert ban_jinja is not None
    assert _van_ban(ban_jinja).count("{{thanh_vien_co_mat}}") == 1

    ra = DocumentExporter().xuat_docx(
        ban_jinja, {k: "X" for k in _keys(mau).values()}, la_ban_nhap=False
    )
    assert "…" not in _van_ban(ra)


def test_nhieu_o_tren_cung_mot_dong_khong_lech_offset():
    """Thay từ trái sang phải sẽ làm lệch offset các ô sau — phải thay từ phải sang trái."""
    doc = Document()
    doc.add_paragraph("Hôm nay vào hồi …… ngày …… tháng ……")
    buf = BytesIO()
    doc.save(buf)
    mau = buf.getvalue()

    ban_jinja = chuyen_sang_jinja(mau, {0: "gio", 1: "ngay", 2: "thang"})
    assert ban_jinja is not None
    assert _van_ban(ban_jinja) == "Hôm nay vào hồi {{gio}} ngày {{ngay}} tháng {{thang}}"

    ra = DocumentExporter().xuat_docx(
        ban_jinja, {"gio": "14", "ngay": "16", "thang": "08"}, la_ban_nhap=False
    )
    assert _van_ban(ra) == "Hôm nay vào hồi 14 ngày 16 tháng 08"


def test_giu_nguyen_van_ban_ngoai_vung_thay():
    mau = _mau()
    ban_jinja = chuyen_sang_jinja(mau, {0: "ten_cong_ty"})
    assert ban_jinja is not None
    assert "Tên công ty: {{ten_cong_ty}}" in _van_ban(ban_jinja)
    # Các ô KHÔNG được yêu cầu thay phải còn nguyên dấu chấm.
    assert "………………………………………" in _van_ban(ban_jinja)


def test_khong_co_hit_nao_thi_tra_none():
    assert chuyen_sang_jinja(_mau(), {}) is None


def test_hit_index_ngoai_pham_vi_bi_bo_qua_khong_no():
    mau = _mau()
    assert chuyen_sang_jinja(mau, {999: "khong_ton_tai"}) is None


def test_khoa_ban_jinja_suy_ra_tu_key_goc():
    assert khoa_ban_jinja("templates/u/t/a.docx") == "templates/u/t/a.docx.jinja.docx"
