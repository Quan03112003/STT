"""Thể thức và kỹ thuật trình bày văn bản hành chính theo **Nghị định 30/2020/NĐ-CP**.

Nguồn: Phụ lục I (thể thức, kỹ thuật trình bày) và Phụ lục III (mẫu trình bày) ban hành kèm
Nghị định số 30/2020/NĐ-CP ngày 05/3/2020 của Chính phủ. Bản `.docx` gốc của ba phụ lục nằm ở
`D:\\provin\\phuluc` (không đưa vào repo — là văn bản quy phạm, không phải mã nguồn).

=== VÌ SAO TÁCH RA MỘT MODULE RIÊNG ===

Trước đây `MinutesTemplateBuilder` dựng mẫu bằng `Document()` mặc định của python-docx: Calibri
11pt, lề 1 inch (25,4 mm), heading màu xanh Calibri Light. Không có con số nào trong đó đúng
với quy định — và cái sai không nhìn ra được khi đọc code, vì code không hề nhắc tới cỡ chữ.

Đưa hằng số ra đây kèm số hiệu điều khoản để mỗi con số tra ngược được về câu chữ sinh ra nó.
Khi Nghị định sửa (hoặc khi có người hỏi "sao lại 14 chứ không phải 13"), chỉ phải sửa/đọc một
chỗ thay vì lần theo từng lời gọi `Pt(...)` rải rác.

=== KHOẢNG CHO PHÉP, VÀ GIÁ TRỊ ĐÃ CHỌN ===

Nghị định cho khoảng chứ không cho một con số ("cỡ chữ từ 13 đến 14", "cách mép trái 30 - 35
mm"). Mỗi hằng số dưới đây ghi rõ khoảng hợp lệ trong chú thích; giá trị chọn là giá trị thông
dụng nhất ở cơ quan nhà nước Việt Nam. Đổi sang giá trị khác TRONG khoảng vẫn hợp quy — đổi ra
ngoài khoảng thì không.
"""

from __future__ import annotations

from docx.enum.section import WD_SECTION_START
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.oxml.shared import OxmlElement
from docx.shared import Cm, Mm, Pt, RGBColor
from docx.table import _Cell
from docx.text.paragraph import Paragraph

# ============================================================================
# Phụ lục I, Phần I, Mục I — QUY ĐỊNH CHUNG
# ============================================================================

# §1. "Khổ giấy: Khổ A4 (210 mm x 297 mm)."
KHO_GIAY_RONG = Mm(210)
KHO_GIAY_CAO = Mm(297)

# §3. "Cách mép trên và mép dưới 20 - 25 mm, cách mép trái 30 - 35 mm, cách mép phải 15 - 20 mm."
LE_TREN = Mm(20)  # hợp lệ: 20-25
LE_DUOI = Mm(20)  # hợp lệ: 20-25
LE_TRAI = Mm(30)  # hợp lệ: 30-35 (chừa chỗ đóng gáy/kẹp hồ sơ)
LE_PHAI = Mm(15)  # hợp lệ: 15-20 — xem ghi chú twip bên dưới
#
# Lề phải nằm sát mép dưới của khoảng cho phép, và `.docx` lưu lề bằng TWIP (1/1440 inch) chứ
# không lưu milimét: 15 mm = 850,39 twip -> lưu 850 twip -> đọc ngược ra 14,993 mm. Hụt 7
# micromét so với mức 15 mm §3 đòi, và KHÔNG cách nào tránh được — không số twip nguyên nào
# bằng đúng 15 mm. Word hiện "1,5 cm" và in ra đúng như vậy.
#
# Ai cần con số đọc ngược cũng nằm gọn trong khoảng thì đổi LE_PHAI thành Mm(20); đánh đổi là
# vùng chữ hẹp lại 5 mm.

# §4. "Phông chữ tiếng Việt Times New Roman, bộ mã ký tự Unicode theo Tiêu chuẩn Việt Nam
# TCVN 6909:2001, màu đen."
#
# TCVN 6909:2001 chính là Unicode dựng sẵn — `.docx` vốn đã lưu văn bản bằng UTF-8 nên điều
# kiện bộ mã tự thoả. Điều KHÔNG tự thoả là phông và màu: python-docx mặc định Calibri, và
# style `Heading N` mặc định màu xanh (#2F5496) — cả hai đều sai quy định.
PHONG_CHU = "Times New Roman"
MAU_CHU = RGBColor(0x00, 0x00, 0x00)

# §7. "Số trang văn bản: Được đánh từ số 1, bằng chữ số Ả Rập, cỡ chữ 13 đến 14, kiểu chữ đứng,
# được đặt canh giữa theo chiều ngang trong phần lề trên của văn bản, không hiển thị số trang
# thứ nhất."
CO_SO_TRANG = Pt(14)  # hợp lệ: 13-14

# ============================================================================
# Phụ lục I, Phần I, Mục II — CÁC THÀNH PHẦN THỂ THỨC CHÍNH
# ============================================================================

# §1a. Quốc hiệu: "chữ in hoa, cỡ chữ từ 12 đến 13, kiểu chữ đứng, đậm".
CO_QUOC_HIEU = Pt(13)  # hợp lệ: 12-13
QUOC_HIEU = "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM"

# §1b. Tiêu ngữ: "chữ in thường, cỡ chữ từ 13 đến 14, kiểu chữ đứng, đậm [...] giữa các cụm từ
# có gạch nối (-), có cách chữ; phía dưới có đường kẻ ngang, nét liền, có độ dài bằng độ dài
# của dòng chữ."
CO_TIEU_NGU = Pt(14)  # hợp lệ: 13-14
TIEU_NGU = "Độc lập - Tự do - Hạnh phúc"

# §2b. Tên cơ quan ban hành: "chữ in hoa, cỡ chữ từ 12 đến 13, kiểu chữ đứng, đậm [...] phía
# dưới có đường kẻ ngang, nét liền, có độ dài bằng từ 1/3 đến 1/2 độ dài của dòng chữ".
# Tên cơ quan chủ quản trực tiếp: cùng cỡ, cùng in hoa, nhưng KHÔNG đậm.
CO_TEN_CO_QUAN = Pt(13)  # hợp lệ: 12-13

# §3c. "Từ 'Số' được trình bày bằng chữ in thường, cỡ chữ 13, kiểu chữ đứng [...] Ký hiệu của
# văn bản được trình bày bằng chữ in hoa, cỡ chữ 13, kiểu chữ đứng." Ở đây là con số cố định
# 13, không phải khoảng.
CO_SO_KY_HIEU = Pt(13)

# §4c. Địa danh và thời gian: "chữ in thường, cỡ chữ từ 13 đến 14, kiểu chữ nghiêng".
CO_DIA_DANH = Pt(14)  # hợp lệ: 13-14

# §5b. Tên loại văn bản: "chữ in hoa, cỡ chữ từ 13 đến 14, kiểu chữ đứng, đậm". Trích yếu nội
# dung ngay dưới: "chữ in thường, cỡ chữ từ 13 đến 14, kiểu chữ đứng, đậm", dưới trích yếu có
# đường kẻ ngang dài 1/3 đến 1/2 dòng chữ.
CO_TEN_LOAI = Pt(14)  # hợp lệ: 13-14

# §6e. "Nội dung văn bản được trình bày bằng chữ in thường, được canh đều cả hai lề, kiểu chữ
# đứng; cỡ chữ từ 13 đến 14; khi xuống dòng, chữ đầu dòng lùi vào 1 cm hoặc 1,27 cm; khoảng
# cách giữa các đoạn văn tối thiểu là 6pt; khoảng cách giữa các dòng tối thiểu là dòng đơn,
# tối đa là 1,5 lines."
CO_NOI_DUNG = Pt(14)  # hợp lệ: 13-14
THUT_DAU_DONG = Cm(1)  # hợp lệ: 1 cm hoặc 1,27 cm
CACH_DOAN = Pt(6)  # tối thiểu 6pt
GIAN_DONG = 1.5  # tối thiểu 1.0 (dòng đơn), tối đa 1.5

# §7đ. Quyền hạn, chức vụ người ký: "chữ in hoa, cỡ chữ từ 13 đến 14, kiểu chữ đứng, đậm".
# Họ tên người ký: "chữ in thường, cỡ chữ từ 13 đến 14, kiểu chữ đứng, đậm, được đặt canh giữa
# quyền hạn, chức vụ của người ký".
CO_CHU_KY = Pt(14)  # hợp lệ: 13-14

# §9d. Nơi nhận (ô 9b, áp dụng chung mọi loại văn bản): từ "Nơi nhận" là "chữ in thường, cỡ chữ
# 12, kiểu chữ nghiêng, đậm"; phần liệt kê là "chữ in thường, cỡ chữ 11, kiểu chữ đứng".
# Hai con số cố định, KHÔNG phải khoảng — đây là chỗ duy nhất trong văn bản dùng cỡ < 13.
CO_NOI_NHAN_NHAN = Pt(12)
CO_NOI_NHAN_DANH_SACH = Pt(11)


# ============================================================================
# Hàm áp dụng
# ============================================================================


def dat_kho_giay(document) -> None:
    """A4 dọc + lề theo §1 và §3. Áp cho MỌI section, không chỉ section đầu.

    python-docx mặc định khổ Letter (215,9 x 279,4 mm) — hẹp hơn A4 6 mm và ngắn hơn 18 mm. In
    ra máy in cấu hình A4 thì Word co giãn nội dung, làm sai toàn bộ số đo lề đã đặt ở đây.
    """
    for section in document.sections:
        section.start_type = WD_SECTION_START.NEW_PAGE
        section.page_width = KHO_GIAY_RONG
        section.page_height = KHO_GIAY_CAO
        section.top_margin = LE_TREN
        section.bottom_margin = LE_DUOI
        section.left_margin = LE_TRAI
        section.right_margin = LE_PHAI


def dat_phong_chu_mac_dinh(document) -> None:
    """Times New Roman đen, cỡ nội dung, cho style `Normal` — §4.

    Phải đặt `w:rFonts` cho cả bốn thuộc tính (`ascii`, `hAnsi`, `eastAsia`, `cs`) chứ không chỉ
    gán `font.name`: python-docx chỉ ghi `w:ascii` + `w:hAnsi`, nên ký tự nào Word xếp vào nhóm
    East Asian (dấu tiếng Việt tổ hợp ở một số bộ gõ) vẫn rơi về phông mặc định của theme — ra
    file trông "gần đúng" mà soi kỹ thì hai phông lẫn nhau trong cùng một dòng.
    """
    style = document.styles["Normal"]
    style.font.name = PHONG_CHU
    style.font.size = CO_NOI_DUNG
    style.font.color.rgb = MAU_CHU

    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for thuoc_tinh in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(thuoc_tinh), PHONG_CHU)


def dat_so_trang(document) -> None:
    """Số trang canh giữa trong lề trên, ẩn ở trang 1 — §7.

    "Không hiển thị số trang thứ nhất" làm bằng cờ `different first page` của Word rồi để trống
    header trang đầu, KHÔNG phải bằng cách bắt đầu đếm từ 2: quy định nói rõ "được đánh từ số
    1", tức trang 2 phải mang số 2.
    """
    for section in document.sections:
        section.different_first_page_header_footer = True

        header = section.header
        header.is_linked_to_previous = False
        doan = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
        doan.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _chen_truong_so_trang(doan)

        # Trang đầu: header riêng, để trắng.
        section.first_page_header.is_linked_to_previous = False


def _chen_truong_so_trang(doan: Paragraph) -> None:
    """Chèn trường `PAGE` của Word.

    Dùng `w:fldSimple` (một thẻ) thay cho bộ ba `fldChar begin / instrText / fldChar end`:
    ngắn hơn, và Word/LibreOffice đều tính lại giá trị khi mở file nên không cần cache sẵn kết
    quả.
    """
    truong = OxmlElement("w:fldSimple")
    truong.set(qn("w:instr"), "PAGE")

    chay = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    phong = OxmlElement("w:rFonts")
    for thuoc_tinh in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        phong.set(qn(thuoc_tinh), PHONG_CHU)
    co = OxmlElement("w:sz")
    co.set(qn("w:val"), str(int(CO_SO_TRANG.pt * 2)))  # nửa-point
    rpr.append(phong)
    rpr.append(co)
    chay.append(rpr)
    truong.append(chay)

    doan._p.append(truong)


def dinh_dang_noi_dung(
    doan: Paragraph, *, thut_dau_dong: bool = True, thut_ca_khoi: bool = False
) -> Paragraph:
    """Canh đều hai lề, thụt đầu dòng 1 cm, cách đoạn 6pt, giãn dòng 1,5 — §6e.

    Ba kiểu thụt lề, chọn theo nội dung đoạn:

        mặc định            thụt DÒNG ĐẦU 1 cm      -> đoạn văn xuôi
        thut_ca_khoi=True   thụt CẢ ĐOẠN 1 cm       -> giá trị nhiều dòng (danh sách)
        thut_dau_dong=False không thụt              -> nhãn mục, dòng kẻ, chữ ký

    `thut_ca_khoi` có vì giá trị trường `list` xuống dòng bằng `<w:br/>` (xem `document_exporter`
    và `tat_gian_chu_khi_ngat_dong`): thụt-dòng-đầu chỉ ăn vào dòng ĐẦU TIÊN, nên render ra
    "- Anh C" lùi 1 cm còn "- Chị B" sát lề trái — cùng một danh sách mà hai mức lề khác nhau.
    Thụt cả đoạn cho mọi dòng thẳng hàng, vẫn đúng §6e ("chữ đầu dòng lùi vào 1 cm").
    """
    doan.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    dinh_dang = doan.paragraph_format
    if thut_ca_khoi:
        dinh_dang.left_indent = THUT_DAU_DONG
        dinh_dang.first_line_indent = None
    else:
        dinh_dang.first_line_indent = THUT_DAU_DONG if thut_dau_dong else None
    dinh_dang.space_after = CACH_DOAN
    dinh_dang.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    dinh_dang.line_spacing = GIAN_DONG
    return doan


def them_ke_ngang(o: _Cell | object, *, rong_o: Mm, ty_le: float = 1.0) -> Paragraph:
    """Thêm đường kẻ ngang nét liền NGAY DƯỚI dòng chữ vừa viết — §1b (dưới Tiêu ngữ), §2b
    (dưới tên cơ quan), §5b (dưới trích yếu).

        ty_le=1.0   -> dài bằng cả dòng chữ  (Tiêu ngữ, §1b)
        ty_le=0.4   -> khoảng 1/3 đến 1/2    (tên cơ quan §2b, trích yếu §5b)

    === VÌ SAO LÀ MỘT ĐOẠN RIÊNG, KHÔNG PHẢI VIỀN DƯỚI CỦA CHÍNH DÒNG CHỮ ===

    Word không có khái niệm "đường kẻ dài bằng dòng chữ": viền dưới của đoạn luôn kéo hết chiều
    rộng VÙNG CHỮ của đoạn đó. Muốn kẻ ngắn lại thì phải thụt lề — mà thụt lề bóp luôn chỗ cho
    chữ.

    Bản đầu đặt viền thẳng lên đoạn chứa chữ và bị đúng lỗi đó: `ty_le=0.4` trên ô rộng 60 mm
    chừa lại 24 mm, "TÊN CƠ QUAN, TỔ CHỨC" vỡ thành 4 dòng (nhìn ra khi render PDF, soi XML
    không thấy vì cỡ chữ và viền đều đúng cả).

    Nên đường kẻ đi vào một đoạn rỗng riêng: thụt lề nó bao nhiêu cũng được vì nó không chứa
    chữ nào. Cỡ chữ 1pt để đoạn rỗng gần như không chiếm chiều cao, đường kẻ sát ngay dòng trên.
    """
    doan = o.add_paragraph()
    doan.alignment = WD_ALIGN_PARAGRAPH.CENTER
    dinh_dang = doan.paragraph_format
    dinh_dang.space_before = Pt(0)
    dinh_dang.space_after = Pt(0)
    dinh_dang.line_spacing = 1.0
    if ty_le < 1.0:
        thut = Mm(rong_o.mm * (1.0 - ty_le) / 2)
        dinh_dang.left_indent = thut
        dinh_dang.right_indent = thut
    doan.add_run("").font.size = Pt(1)

    ppr = doan._p.get_or_add_pPr()
    vien = OxmlElement("w:pBdr")
    duoi = OxmlElement("w:bottom")
    duoi.set(qn("w:val"), "single")
    duoi.set(qn("w:sz"), "6")  # 6 đơn vị 1/8 pt = 0,75 pt — nét mảnh, đúng kiểu văn bản hành chính
    duoi.set(qn("w:space"), "1")
    duoi.set(qn("w:color"), "000000")
    vien.append(duoi)
    ppr.append(vien)
    return doan


def tat_gian_chu_khi_ngat_dong(document) -> None:
    """Bật cờ tương thích `doNotExpandShiftReturn` của Word.

    §6e bắt nội dung "canh đều cả hai lề". Nhưng `DocumentExporter` bọc giá trị trường `list`
    bằng `docxtpl.Listing`, và `Listing` ngắt dòng bằng `<w:br/>` chứ không tách thành nhiều
    đoạn — với Word, dòng kết thúc bằng `<w:br/>` KHÔNG phải dòng cuối đoạn, nên nó bị kéo giãn
    cho đủ hai lề.

    Đo được khi render PDF: danh sách người tham dự ra thành

        Thành   phần   tham   dự:   -   Nguyễn   Văn   A

    Cờ này bảo Word đừng giãn những dòng như vậy, giữ nguyên canh đều cho phần còn lại. Sửa ở
    tầng trình bày nên không phải đụng vào `Listing` — cách bọc đó có lý do riêng của nó, xem
    docstring `document_exporter.py`.
    """
    cai_dat = document.settings.element
    tuong_thich = cai_dat.find(qn("w:compat"))
    if tuong_thich is None:
        tuong_thich = OxmlElement("w:compat")
        cai_dat.append(tuong_thich)
    if tuong_thich.find(qn("w:doNotExpandShiftReturn")) is None:
        tuong_thich.append(OxmlElement("w:doNotExpandShiftReturn"))


def dat_bang_khong_ke(bang, *rong_cot: Mm) -> None:
    """Bảng dùng để CANH CỘT, không phải để kẻ ô: xoá viền và khoá bề rộng cột.

    Khối "tên cơ quan | Quốc hiệu" và khối chữ ký đều là bảng 2 cột. Văn bản hành chính không
    có ô kẻ ở hai chỗ đó, mà python-docx thì tạo bảng kẻ đủ bốn cạnh nếu không xoá.

    === VÌ SAO PHẢI KHOÁ BỀ RỘNG, KHÔNG CHỈ GÁN `cell.width` ===

    Mặc định bảng Word ở chế độ autofit: `cell.width` chỉ là gợi ý, Word co giãn cột theo nội
    dung thật. Gán 105 mm mà Word dựng ra 101 mm thì mọi phép tính dựa trên bề rộng đó đều lệch
    — đo khi render PDF: đường kẻ dưới Tiêu ngữ tính theo 105 mm hoá ra dài hơn hẳn dòng chữ nó
    gạch dưới, sai §1b ("độ dài bằng độ dài của dòng chữ").

    `w:tblLayout fixed` + `autofit=False` làm con số khai báo thành con số thật.
    """
    tbl_pr = bang._tbl.tblPr

    vien = OxmlElement("w:tblBorders")
    for canh in ("top", "left", "bottom", "right", "insideH", "insideV"):
        the = OxmlElement(f"w:{canh}")
        the.set(qn("w:val"), "none")
        the.set(qn("w:sz"), "0")
        vien.append(the)
    tbl_pr.append(vien)

    bang.autofit = False
    bo_cuc = OxmlElement("w:tblLayout")
    bo_cuc.set(qn("w:type"), "fixed")
    tbl_pr.append(bo_cuc)

    # Khử lề trong của ô. Word mặc định chừa 0,19 cm mỗi bên, tức mỗi ô mất 3,8 mm chỗ chữ mà
    # không khai ở đâu cả — đo thật: ô 97 mm chỉ còn 93,2 mm dùng được, vừa đúng dưới bề rộng
    # Quốc hiệu (92,6 mm) nên nó vỡ làm hai dòng. Bảng ở đây chỉ để canh cột, lề trong không
    # phục vụ gì ngoài việc làm sai mọi phép tính dựa trên bề rộng khai báo.
    le_o = OxmlElement("w:tblCellMar")
    for canh in ("top", "left", "bottom", "right"):
        the = OxmlElement(f"w:{canh}")
        the.set(qn("w:w"), "0")
        the.set(qn("w:type"), "dxa")
        le_o.append(the)
    tbl_pr.append(le_o)

    # Bề rộng phải đặt trên CẢ cột lẫn từng ô: Word đọc `w:gridCol` để dựng lưới, còn `w:tcW`
    # của ô mới là thứ thắng khi hai chỗ lệch nhau.
    for cot, rong in zip(bang.columns, rong_cot):
        cot.width = rong
    for hang in bang.rows:
        for o, rong in zip(hang.cells, rong_cot):
            o.width = rong


def them_dong(
    o: _Cell | object,
    van_ban: str,
    *,
    co_chu: Pt,
    dam: bool = False,
    nghieng: bool = False,
    in_hoa: bool = False,
    canh: WD_ALIGN_PARAGRAPH = WD_ALIGN_PARAGRAPH.CENTER,
    dung_doan_dau: bool = False,
) -> Paragraph:
    """Thêm một dòng đã định dạng đúng thể thức vào ô bảng hoặc vào document.

    `in_hoa` viết hoa bằng `str.upper()` chứ không dùng thuộc tính `all caps` của Word: quy định
    nói "chữ in hoa", tức ký tự thật phải là chữ hoa. Dùng `all caps` thì khi sao chép chữ ra
    nơi khác nó trở lại chữ thường, và bộ quét mẫu đọc `paragraph.text` cũng thấy chữ thường.

    `dung_doan_dau=True` dùng lại đoạn rỗng sẵn có của ô bảng thay vì thêm đoạn mới — ô bảng mới
    tạo luôn có sẵn một đoạn rỗng, không dùng lại thì đầu ô thừa một dòng trắng.
    """
    if dung_doan_dau and getattr(o, "paragraphs", None) and not o.paragraphs[0].runs:
        doan = o.paragraphs[0]
    else:
        doan = o.add_paragraph()

    doan.alignment = canh
    doan.paragraph_format.space_after = Pt(0)
    doan.paragraph_format.line_spacing = 1.0

    chay = doan.add_run(van_ban.upper() if in_hoa else van_ban)
    chay.font.name = PHONG_CHU
    chay.font.size = co_chu
    chay.font.bold = dam
    chay.font.italic = nghieng
    chay.font.color.rgb = MAU_CHU
    # Cùng lý do như `dat_phong_chu_mac_dinh`: `font.name` không ghi `w:eastAsia`.
    chay._element.rPr.rFonts.set(qn("w:eastAsia"), PHONG_CHU)
    return doan
