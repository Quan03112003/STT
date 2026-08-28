"""Kiểm mẫu biên bản chuẩn có ĐÚNG thể thức Nghị định 30/2020/NĐ-CP.

Không mock gì cả: dựng file `.docx` thật rồi mở lại bằng python-docx và đo. Mỗi test đối chiếu
một điều khoản cụ thể của Phụ lục I, ghi số hiệu ngay trong tên hoặc docstring để khi test đỏ
thì biết ngay đang vi phạm quy định nào.

=== ĐIỀU NHỮNG TEST NÀY KHÔNG BẮT ĐƯỢC ===

Đọc XML chỉ xác nhận thuộc tính ĐÃ ĐƯỢC ĐẶT, không xác nhận trang in ra trông ra sao. Ba lỗi
thật của bản đầu — tên cơ quan vỡ 4 dòng, đường kẻ dài hơn dòng chữ, danh sách bị kéo giãn hai
lề — đều lọt qua kiểu kiểm tra này vì cỡ chữ và viền đều đúng cả; chỉ lộ ra khi render PDF và
nhìn bằng mắt. Sửa bố cục thì phải render lại mà xem, đừng tin mỗi test xanh.
"""

from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

from src.agents.nodes.template_parser import TemplateFieldParser
from src.services.document_exporter import DocumentExporter
from src.services.minutes_field_resolver import _VAI_THEO_KEY
from src.services.minutes_template_builder import _MUC_NOI_DUNG, MinutesTemplateBuilder
from src.services.nghi_dinh_30 import PHONG_CHU, QUOC_HIEU, TIEU_NGU


def _mau() -> Document:
    return Document(BytesIO(MinutesTemplateBuilder().tao_mau_chuan()))


def _moi_doan(document: Document) -> list:
    """Mọi đoạn văn, kể cả đoạn nằm trong ô bảng — Quốc hiệu và khối chữ ký đều ở trong bảng."""
    doan = list(document.paragraphs)
    for bang in document.tables:
        for hang in bang.rows:
            for o in hang.cells:
                doan.extend(o.paragraphs)
    return doan


def _tim(document: Document, chuoi: str):
    for p in _moi_doan(document):
        if chuoi in p.text:
            return p
    raise AssertionError(f"khong tim thay doan chua {chuoi!r}")


# ============================================================ Mục I — quy định chung


def test_kho_giay_a4() -> None:
    """§1: Khổ A4 (210 mm x 297 mm)."""
    section = _mau().sections[0]
    assert round(section.page_width.mm) == 210
    assert round(section.page_height.mm) == 297


# Word lưu lề bằng TWIP (1/1440 inch = 0,0176 mm), không lưu milimét. 15 mm = 850,39 twip, lưu
# xuống còn 850 twip, đọc ngược ra 14,993 mm — hụt 7 micromét so với mức tối thiểu §3 đòi.
#
# Đây KHÔNG phải đặt sai lề mà là giới hạn của định dạng: không có số twip nguyên nào bằng đúng
# 15 mm, nên không file `.docx` nào trên đời lưu được đúng 15 mm. Word vẫn hiện "1,5 cm" trong
# hộp Page Setup và in ra đúng như vậy.
#
# Vì thế biên độ so sánh là MỘT twip ở mỗi đầu — đúng bằng độ phân giải lưu trữ, không phải một
# con số nới ra cho test xanh.
_MOT_TWIP_MM = 25.4 / 1440


def _trong_khoang(gia_tri_mm: float, thap: float, cao: float) -> bool:
    return thap - _MOT_TWIP_MM <= gia_tri_mm <= cao + _MOT_TWIP_MM


def test_le_trang_trong_khoang_cho_phep() -> None:
    """§3: trên/dưới 20-25 mm, trái 30-35 mm, phải 15-20 mm."""
    section = _mau().sections[0]
    assert _trong_khoang(section.top_margin.mm, 20, 25)
    assert _trong_khoang(section.bottom_margin.mm, 20, 25)
    assert _trong_khoang(section.left_margin.mm, 30, 35)
    assert _trong_khoang(section.right_margin.mm, 15, 20)


def test_phong_chu_times_new_roman_mau_den() -> None:
    """§4: Times New Roman, màu đen.

    Kiểm cả `w:eastAsia` chứ không chỉ `font.name`: thiếu thuộc tính đó thì Word lấy phông
    theme cho một phần ký tự, ra file lẫn hai phông trong cùng một dòng.
    """
    style = _mau().styles["Normal"]
    assert style.font.name == PHONG_CHU
    assert str(style.font.color.rgb) == "000000"

    rfonts = style.element.rPr.find(qn("w:rFonts"))
    for thuoc_tinh in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        assert rfonts.get(qn(thuoc_tinh)) == PHONG_CHU, thuoc_tinh


def test_so_trang_canh_giua_le_tren_va_an_o_trang_dau() -> None:
    """§7: canh giữa trong lề trên, không hiển thị số trang thứ nhất."""
    section = _mau().sections[0]
    assert section.different_first_page_header_footer is True

    doan = section.header.paragraphs[0]
    assert doan.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert "fldSimple" in doan._p.xml
    assert 'w:instr="PAGE"' in doan._p.xml

    # Trang đầu để trắng — nếu đây có chữ thì cờ trên vô nghĩa.
    assert all(not p.text.strip() for p in section.first_page_header.paragraphs)


# ============================================================ Mục II — thành phần thể thức


def test_quoc_hieu_in_hoa_dam_co_12_den_13() -> None:
    """§1a."""
    doan = _tim(_mau(), QUOC_HIEU)
    chay = doan.runs[0]
    assert chay.text == QUOC_HIEU == QUOC_HIEU.upper()
    assert chay.font.bold is True
    assert chay.font.italic is not True
    assert 12 <= chay.font.size.pt <= 13


def test_tieu_ngu_in_thuong_dam_co_13_den_14_va_co_duong_ke() -> None:
    """§1b: đậm, cỡ 13-14, phía dưới có đường kẻ ngang nét liền."""
    document = _mau()
    doan = _tim(document, TIEU_NGU)
    chay = doan.runs[0]
    assert chay.font.bold is True
    assert 13 <= chay.font.size.pt <= 14

    # Đường kẻ nằm ở đoạn RIÊNG ngay sau, không phải viền của chính dòng chữ (thụt lề để co
    # đường kẻ sẽ bóp luôn chỗ cho chữ — xem docstring `them_ke_ngang`).
    o_chua = next(
        o
        for bang in document.tables
        for hang in bang.rows
        for o in hang.cells
        if any(TIEU_NGU in p.text for p in o.paragraphs)
    )
    vi_tri = [p.text for p in o_chua.paragraphs].index(TIEU_NGU)
    assert "w:pBdr" in o_chua.paragraphs[vi_tri + 1]._p.xml


def test_ten_co_quan_in_hoa_co_12_den_13() -> None:
    """§2b: tên cơ quan ban hành in hoa đậm; cơ quan chủ quản in hoa KHÔNG đậm."""
    document = _mau()
    chu_quan = _tim(document, "CHỦ QUẢN").runs[0]
    assert chu_quan.font.bold is not True
    assert 12 <= chu_quan.font.size.pt <= 13

    ban_hanh = [
        p for p in _moi_doan(document) if p.text.strip() == "TÊN CƠ QUAN, TỔ CHỨC"
    ][0]
    assert ban_hanh.runs[0].font.bold is True
    assert 12 <= ban_hanh.runs[0].font.size.pt <= 13


def test_so_ky_hieu_co_13() -> None:
    """§3c: cỡ 13 cố định, không phải khoảng."""
    chay = _tim(_mau(), "/BB-").runs[0]
    assert chay.font.size.pt == 13
    assert chay.font.bold is not True


def test_dia_danh_va_ngay_thang_kieu_nghieng() -> None:
    """§4c: chữ in thường, cỡ 13-14, kiểu chữ NGHIÊNG.

    Tìm theo ", ngày" có dấu phẩy đứng trước: chữ "ngày" trần còn nằm ở dòng kết thúc cuộc họp
    trong phần nội dung, mà dòng đó KHÔNG nghiêng.
    """
    chay = _tim(_mau(), "..........., ngày").runs[0]
    assert chay.font.italic is True
    assert 13 <= chay.font.size.pt <= 14


def test_ten_loai_in_hoa_dam_canh_giua() -> None:
    """§5b: tên loại "BIÊN BẢN" in hoa, đậm, canh giữa."""
    doan = _tim(_mau(), "BIÊN BẢN")
    assert doan.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert doan.runs[0].text == "BIÊN BẢN"
    assert doan.runs[0].font.bold is True
    assert 13 <= doan.runs[0].font.size.pt <= 14


def test_noi_dung_canh_deu_hai_le_thut_dau_dong_va_gian_dong() -> None:
    """§6e: canh đều hai lề, lùi 1 cm hoặc 1,27 cm, cách đoạn ≥ 6pt, giãn dòng ≤ 1,5."""
    doan = _tim(_mau(), "{{ noi_dung_thao_luan }}")
    assert doan.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY

    dinh_dang = doan.paragraph_format
    thut = dinh_dang.left_indent or dinh_dang.first_line_indent
    assert thut is not None and round(thut.cm, 2) in (1.0, 1.27)
    assert dinh_dang.space_after.pt >= 6
    assert 1.0 <= dinh_dang.line_spacing <= 1.5


def test_gia_tri_nhieu_dong_thut_ca_khoi_khong_phai_chi_dong_dau() -> None:
    """Thụt-dòng-đầu chỉ ăn vào dòng đầu tiên, nên danh sách xuống dòng bằng `<w:br/>` sẽ ra
    dòng đầu lùi 1 cm còn các dòng sau sát lề — cùng một danh sách hai mức lề khác nhau."""
    dinh_dang = _tim(_mau(), "{{ ds_quyet_dinh }}").paragraph_format
    assert dinh_dang.left_indent is not None
    assert dinh_dang.first_line_indent is None


def test_khoi_chu_ky_co_ca_thu_ky_va_chu_toa() -> None:
    """§7đ + Mẫu 1.9: biên bản có HAI chữ ký, in hoa đậm."""
    document = _mau()
    thu_ky = _tim(document, "THƯ KÝ").runs[0]
    chu_toa = _tim(document, "CHỦ TỌA").runs[0]
    for chay in (thu_ky, chu_toa):
        assert chay.font.bold is True
        assert 13 <= chay.font.size.pt <= 14


def test_noi_nhan_co_12_nghieng_dam_danh_sach_co_11() -> None:
    """§9d ô 9b: "Nơi nhận" cỡ 12 nghiêng đậm, phần liệt kê cỡ 11 đứng. Hai con số CỐ ĐỊNH —
    đây là chỗ duy nhất trong văn bản dùng cỡ nhỏ hơn 13."""
    document = _mau()
    nhan = _tim(document, "Nơi nhận:").runs[0]
    assert nhan.font.size.pt == 12
    assert nhan.font.bold is True
    assert nhan.font.italic is True

    luu = _tim(document, "Lưu: VT").runs[0]
    assert luu.font.size.pt == 11
    assert luu.font.italic is not True


def test_bang_bo_cuc_khong_ke_o() -> None:
    """Bảng chỉ để canh cột: không viền, và khoá bề rộng để phép tính đường kẻ không lệch."""
    for bang in _mau().tables:
        xml = bang._tbl.tblPr.xml
        assert "w:tblBorders" in xml
        assert 'w:val="none"' in xml
        assert 'w:type="fixed"' in xml


# ============================================================ Ăn khớp với luồng điền


def test_moi_bien_deu_co_vai_tat_dinh() -> None:
    """Mọi tên biến trong `_MUC_NOI_DUNG` PHẢI khớp một khoá của `_VAI_THEO_KEY`.

    Lệch một ký tự là trường đó tuột khỏi `MinutesFieldResolver` rơi xuống `FieldMapper` (LLM)
    — vẫn điền được nên không ai thấy gì sai, chỉ là chậm hơn, tốn tiền hơn và có thể bịa.
    """
    for _, ten_bien in _MUC_NOI_DUNG:
        assert ten_bien in _VAI_THEO_KEY, ten_bien


def test_parser_doc_duoc_moi_bien_qua_nhanh_jinja() -> None:
    """Mẫu phải đi nhánh Jinja của `TemplateFieldParser`, không rơi xuống nhánh quét mục."""
    bien = TemplateFieldParser()._lay_bien_jinja(MinutesTemplateBuilder().tao_mau_chuan())

    assert "tieu_de_cuoc_hop" in bien
    assert {"gio", "phut", "ngay", "thang", "nam"} <= bien
    assert {ten for _, ten in _MUC_NOI_DUNG} <= bien
    # Ba trường không suy ra được từ bản ghi âm nhưng vẫn là biến, để màn HITL hiện ô nhập.
    assert {"dia_diem", "chu_tri", "thu_ky"} <= bien


def test_render_that_khong_con_bien_chua_thay_the() -> None:
    """Chạy hết đường: mẫu -> `DocumentExporter` -> `.docx` đã điền."""
    gia_tri = {ten: f"gia tri {ten}" for ten in ("dia_diem", "chu_tri", "thu_ky")}
    gia_tri["tieu_de_cuoc_hop"] = "Họp giao ban tuần 35"
    gia_tri.update({k: "01" for k in ("gio", "phut", "ngay", "thang", "nam")})
    gia_tri.update({ten: f"noi dung {ten}" for _, ten in _MUC_NOI_DUNG})

    ra = DocumentExporter().xuat_docx(
        MinutesTemplateBuilder().tao_mau_chuan(), gia_tri, la_ban_nhap=False
    )
    document = Document(BytesIO(ra))
    assert not [p.text for p in _moi_doan(document) if "{{" in p.text]
    assert any("Họp giao ban tuần 35" in p.text for p in _moi_doan(document))


def test_giu_nguyen_the_thuc_sau_khi_render() -> None:
    """Render bằng docxtpl không được làm mất khổ giấy/lề — `DocxTemplate` ghi lại cả file."""
    ra = DocumentExporter().xuat_docx(
        MinutesTemplateBuilder().tao_mau_chuan(),
        {"tieu_de_cuoc_hop": "x"},
        la_ban_nhap=False,
    )
    section = Document(BytesIO(ra)).sections[0]
    assert round(section.page_width.mm) == 210
    assert round(section.left_margin.mm) == 30


def test_nhan_dung_nguyen_van_mau_1_9() -> None:
    """Cách diễn đạt lấy đúng mẫu gốc, không viết lại cho gọn — mẫu chuẩn thì phải giống
    chuẩn, và người dùng đối chiếu với Phụ lục III sẽ thấy trùng khớp."""
    van_ban = "\n".join(p.text for p in _moi_doan(_mau()))
    for nhan in (
        "Thời gian bắt đầu:",
        "Địa điểm:",
        "Thành phần tham dự:",
        "Chủ trì (chủ tọa):",
        "Thư ký (người ghi biên bản):",
        "Nội dung (theo diễn biến cuộc họp/hội nghị/hội thảo):",
        "Cuộc họp (hội nghị, hội thảo) kết thúc vào",
    ):
        assert nhan in van_ban, nhan


def test_khong_con_chu_huong_dan_cua_bieu_mau() -> None:
    """Mẫu 1.9 in ra giấy có sẵn chỉ số chú thích (¹ ² ³ ⁵), mục "Ghi chú" và các dòng "(Chữ
    ký)" — đó là HƯỚNG DẪN cho người điền tay, người ta gạch bỏ khi viết biên bản thật.

    Ở đây phải sạch từ đầu: đường xuất file chỉ thay biến chứ không xoá đoạn nào, nên bất cứ
    chữ hướng dẫn nào còn sót đều đi thẳng vào biên bản ban hành. Test này canh đúng chỗ đó —
    thêm lại một dòng "(Chữ ký)" cho giống mẫu in là test đỏ ngay.
    """
    document = _mau()
    doan = _moi_doan(document)

    chi_so_tren = [
        run.text for p in doan for run in p.runs if run.font.superscript and run.text.strip()
    ]
    assert chi_so_tren == []

    van_ban = "\n".join(p.text for p in doan)
    for chu_huong_dan in (
        "Ghi chú:",
        "(Chữ ký)",
        "Chữ ký của người có thẩm quyền",
        "Họ và tên",
    ):
        assert chu_huong_dan not in van_ban, chu_huong_dan


def test_danh_sach_nguoi_du_hop_nam_o_dong_rieng() -> None:
    """Nhãn "Thành phần tham dự:" phải đứng riêng một dòng, danh sách bắt đầu từ dòng dưới.

    Viết nối tiếp thì người ĐẦU TIÊN bị kéo lên nằm cạnh nhãn còn những người sau xuống dòng,
    nhìn như người đó thuộc về cái nhãn chứ không ngang hàng với các mục còn lại. Đây là trường
    `list` duy nhất nằm ngoài phần Nội dung nên dễ bị bỏ sót khi sửa.
    """
    doan = _moi_doan(_mau())
    vi_tri_nhan = next(
        i for i, p in enumerate(doan) if p.text.strip() == "Thành phần tham dự:"
    )
    ke_tiep = doan[vi_tri_nhan + 1]
    assert ke_tiep.text.strip() == "{{ ds_nguoi_tham_du }}"

    # Thụt cả khối để mọi dòng "- Tên" thẳng hàng, không phải chỉ dòng đầu.
    assert ke_tiep.paragraph_format.left_indent is not None
    assert ke_tiep.paragraph_format.first_line_indent is None
