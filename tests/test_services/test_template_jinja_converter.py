"""Mẫu heuristic phải xuất được ra `.docx` — hồi quy cho lỗi đo 2026-08-19.

Lỗi gốc: `DocumentExporter` render bằng Jinja2, mẫu heuristic chỉ có dấu chấm nên
`render()` trả lại file y nguyên và MỌI giá trị đã điền bị bỏ im lặng.
"""

from io import BytesIO

from docx import Document

from src.agents.nodes.placeholder_scanner import (
    PlaceholderPosition,
    PlaceholderScanner,
)
from src.services.document_exporter import DocumentExporter
from src.services.template_jinja_converter import (
    chuyen_sang_jinja,
    chuyen_sang_jinja_theo_vi_tri,
    khoa_ban_jinja,
)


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


# ----------------------------------------------- định dạng chữ tại chỗ điền (2026-08-26)


def _rpr_cua_run_chua(docx_bytes: bytes, moc: str):
    """`<w:rPr>` của run chứa `moc` — nơi Word đọc font/cỡ/độ đậm của chữ đó."""
    from docx.oxml.ns import qn

    for para in Document(BytesIO(docx_bytes)).paragraphs:
        for run in para.runs:
            if moc in run.text:
                return run._element.find(qn("w:rPr"))
    raise AssertionError(f"Không tìm thấy run chứa {moc!r}")


def _co_the(rpr, ten: str) -> bool:
    from docx.oxml.ns import qn

    return rpr is not None and rpr.find(qn(f"w:{ten}")) is not None


def test_gia_tri_dien_luon_co_font_tuong_minh():
    """Run không khai báo `rFonts` sẽ rơi về font theme của file (Calibri) — lạc hẳn giữa một
    văn bản Times New Roman. Đo được trên bản xuất thật 2026-08-26."""
    doc = Document()
    doc.styles["Normal"].font.name = "Times New Roman"
    doc.add_paragraph("……………………")
    buf = BytesIO()
    doc.save(buf)
    mau = buf.getvalue()

    ban_jinja = chuyen_sang_jinja(mau, {0: "noi_dung_thao_luan"})
    ra = DocumentExporter().xuat_docx(
        ban_jinja, {"noi_dung_thao_luan": "Nội dung đã điền"}, la_ban_nhap=False
    )

    assert _co_the(_rpr_cua_run_chua(ra, "Nội dung đã điền"), "rFonts")


def test_gia_tri_khong_thua_huong_do_dam_cua_nhan():
    """Nhãn nằm CHUNG run với chỗ điền -> giá trị bị in đậm như tiêu đề. Đo được trên bản xuất
    thật: cả danh sách người dự bị in đậm dính vào "I. THÀNH PHẦN THAM DỰ:"."""
    doc = Document()
    doan = doc.add_paragraph()
    chay = doan.add_run("Thành viên có mặt: …………………")
    chay.bold = True
    buf = BytesIO()
    doc.save(buf)
    mau = buf.getvalue()

    ban_jinja = chuyen_sang_jinja(mau, {0: "ds_nguoi_tham_du"})
    ra = DocumentExporter().xuat_docx(
        ban_jinja, {"ds_nguoi_tham_du": "Nguyễn Văn A"}, la_ban_nhap=False
    )

    assert _co_the(_rpr_cua_run_chua(ra, "Thành viên có mặt"), "b"), "nhãn phải CÒN đậm"
    assert not _co_the(_rpr_cua_run_chua(ra, "Nguyễn Văn A"), "b"), "giá trị KHÔNG được đậm"


def test_giu_dinh_dang_khi_run_chi_chua_cho_dien():
    """Run chỉ có dấu chấm là ô người soạn mẫu cố ý định dạng riêng -> tôn trọng."""
    doc = Document()
    doan = doc.add_paragraph()
    doan.add_run("Kết luận: ")
    cham = doan.add_run("…………………")
    cham.bold = True
    buf = BytesIO()
    doc.save(buf)
    mau = buf.getvalue()

    ban_jinja = chuyen_sang_jinja(mau, {0: "ket_luan"})
    ra = DocumentExporter().xuat_docx(ban_jinja, {"ket_luan": "Đã thống nhất"}, la_ban_nhap=False)

    assert _co_the(_rpr_cua_run_chua(ra, "Đã thống nhất"), "b")


def _mot_dong(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    out = BytesIO()
    document.save(out)
    return out.getvalue()


def _dien(text: str, start: int, end: int, gia_tri: str) -> str:
    jinja = chuyen_sang_jinja_theo_vi_tri(
        _mot_dong(text), [(PlaceholderPosition(para_index=0, start=start, end=end), "x")]
    )
    assert jinja is not None
    return _van_ban(DocumentExporter().xuat_docx(jinja, {"x": gia_tri}, la_ban_nhap=False))


def test_chen_khoang_trang_khi_cho_dien_dinh_ngay_vao_chu() -> None:
    """Mẫu Word đời thật hay viết chỗ điền sát chữ vì hàng dấu chấm tự nó đã tách ra nhìn.
    Dấu chấm biến mất là hai chữ dính vào nhau — lỗi trình bày thấy ngay trên văn bản có hiệu
    lực pháp lý."""
    text = "Chủ trì (chủ tọa):........."
    assert _dien(text, len("Chủ trì (chủ tọa):"), len(text), "Nguyễn Văn A") == (
        "Chủ trì (chủ tọa): Nguyễn Văn A"
    )


def test_giu_nguyen_khoang_cach_tac_gia_mau_da_canh() -> None:
    """Đã có khoảng trắng/tab thì KHÔNG chèn thêm — tác giả mẫu canh cột bằng tab, chèn thêm
    là đẩy lệch cả cột."""
    text = "Thời gian bắt đầu:	........."
    ra = _dien(text, text.index("."), len(text), "09 giờ 30")
    assert ra == "Thời gian bắt đầu:	09 giờ 30"
    assert "  " not in ra
