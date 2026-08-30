"""Kiểm `MinutesSectionScanner` — quét mục biên bản theo NHÃN tiếng Việt, không gọi LLM.

Mọi mẫu ở đây dựng bằng `python-docx` ngay trong test (không đọc file cố định trên đĩa) để
test chạy được ở mọi máy/CI, cùng quy ước `test_template_jinja_converter.py`.
"""

from __future__ import annotations

from io import BytesIO

import pytest
from docx import Document

from src.services.document_exporter import DocumentExporter
from src.services.minutes_field_resolver import FieldRole
from src.services.minutes_section_scanner import (
    CAP_A_RAP,
    CAP_LA_MA,
    CAP_NHAN_TRAN,
    KIEU_DUOI,
    KIEU_NOI_TIEP,
    KIEU_SAU_NHAN,
    MinutesSectionScanner,
)
from src.services.template_jinja_converter import chuyen_sang_jinja_theo_vi_tri

_CHAM = "…" * 20


def _mau(*dong: str) -> bytes:
    document = Document()
    for text in dong:
        document.add_paragraph(text)
    out = BytesIO()
    document.save(out)
    return out.getvalue()


def _theo_vai(muc) -> dict[FieldRole, object]:
    return {m.vai: m for m in muc}


def test_nhan_ra_muc_co_hang_cham_o_dong_duoi():
    """Hình dạng phổ biến nhất của mẫu thật: heading một dòng, hàng chấm ở dòng kế."""
    mau = _mau("II. Nội dung cuộc họp:", _CHAM, "IV. Kết luận cuộc họp:", _CHAM)

    muc = MinutesSectionScanner().quet(mau)

    theo_vai = _theo_vai(muc)
    assert set(theo_vai) == {FieldRole.NOI_DUNG_THAO_LUAN, FieldRole.KET_LUAN}
    assert theo_vai[FieldRole.NOI_DUNG_THAO_LUAN].kieu == KIEU_DUOI
    assert theo_vai[FieldRole.NOI_DUNG_THAO_LUAN].vi_tri.para_index == 1
    assert theo_vai[FieldRole.KET_LUAN].vi_tri.para_index == 3


def test_giu_nguyen_nhan_goc_trong_mau_lam_label():
    """Nhãn hiển thị ở HITL #2 phải là chữ NGƯỜI DÙNG thấy trong file Word của họ, không phải
    `field_key` máy sinh — nếu không họ không đối chiếu được."""
    muc = MinutesSectionScanner().quet(_mau("IV. Kết luận cuộc họp:", _CHAM))

    assert muc[0].nhan == "IV. Kết luận cuộc họp"


def test_ket_luan_khong_bi_gan_nham_vai_quyet_dinh():
    """Hồi quy cho quyết định 2026-08-25: "Kết luận cuộc họp" có vai RIÊNG, vì 9/10 cuộc họp
    đo được không có `Fact.type=DECISION` nào — dùng chung vai `quyet_dinh` thì mục này trống
    oan ở phần lớn trường hợp."""
    muc = MinutesSectionScanner().quet(_mau("IV. Kết luận cuộc họp:", _CHAM))

    assert muc[0].vai is FieldRole.KET_LUAN


def test_thay_phan_sau_dau_hai_cham_khi_cham_nam_cung_dong():
    """Chỗ ghi bắt đầu từ HÀNG CHẤM, không phải từ ngay sau dấu hai chấm.

    Bắt đầu ngay sau dấu hai chấm sẽ nuốt luôn khoảng trắng ngăn cách, điền xong ra
    "Ngày họp:27/08/2026" dính liền — nhìn cẩu thả trong một văn bản có hiệu lực pháp lý.
    """
    mau = _mau(f"Ngày họp: {_CHAM}")

    muc = MinutesSectionScanner().quet(mau)

    assert muc[0].vai is FieldRole.NGAY_HOP
    assert muc[0].kieu == KIEU_SAU_NHAN
    assert muc[0].vi_tri.para_index == 0
    assert muc[0].vi_tri.start == len("Ngày họp: ")


def test_noi_vao_cuoi_dong_khi_khong_co_cho_cham_nao():
    """"I. Thành phần tham dự:" mà bên dưới toàn nhãn con — vẫn phải điền được, không được bỏ
    mục đi im lặng."""
    mau = _mau("I. Thành phần tham dự:", "1. Chủ trì: Ông/Bà Nguyễn Văn A")

    muc = MinutesSectionScanner().quet(mau)

    assert muc[0].vai is FieldRole.NGUOI_THAM_DU
    assert muc[0].kieu == KIEU_NOI_TIEP
    assert muc[0].vi_tri.start == muc[0].vi_tri.end


def test_vuot_qua_nhan_con_de_lay_dung_hang_cham():
    """Mẫu thật chèn nhãn con giữa nhãn mục và hàng chấm của nó."""
    mau = _mau(
        "I. Thành phần tham dự:",
        "1. Chủ trì: Ông/Bà …… Chức vụ: ……",
        "2. Thư ký: Ông/Bà …… Chức vụ: ……",
        "3. Thành phần khác:",
        _CHAM,
    )

    muc = MinutesSectionScanner().quet(mau)

    assert muc[0].vi_tri.para_index == 4
    assert muc[0].kieu == KIEU_DUOI


def test_khong_an_hang_cham_cua_muc_khac():
    """Nhìn trước phải DỪNG ở nhãn mục kế tiếp — nếu không, mục trên nuốt chỗ điền của mục dưới
    và một trong hai bị điền nhầm nội dung."""
    mau = _mau("I. Thành phần tham dự:", "II. Nội dung cuộc họp:", _CHAM)

    theo_vai = _theo_vai(MinutesSectionScanner().quet(mau))

    assert theo_vai[FieldRole.NOI_DUNG_THAO_LUAN].vi_tri.para_index == 2
    assert theo_vai[FieldRole.NGUOI_THAM_DU].kieu == KIEU_NOI_TIEP


def test_bo_qua_muc_khong_thuoc_bo_tu_khoa():
    """Nhãn không nằm trong BẤT KỲ tập nào (vai lẫn nhập tay) -> bỏ hẳn, KHÔNG đoán bừa sang
    một vai gần giống. "Biểu quyết"/"Tỷ lệ tán thành" là số liệu hệ thống không có nguồn và
    cũng không phải thứ người dùng gõ tay được từ trí nhớ."""
    mau = _mau("III. Biểu quyết (nếu có):", _CHAM, "Tỷ lệ tán thành:", _CHAM)

    assert MinutesSectionScanner().quet(mau) == []


def test_bo_qua_dong_da_co_noi_dung_that():
    """Dòng đã có chữ sau dấu hai chấm là câu văn/đã điền sẵn, không phải chỗ trống."""
    mau = _mau("Ngày họp: 25/08/2026")

    assert MinutesSectionScanner().quet(mau) == []


def test_chi_giu_muc_dau_tien_khi_hai_nhan_cung_vai():
    """Điền cùng một nội dung vào hai mục là nhân đôi văn bản trong biên bản."""
    mau = _mau("II. Nội dung cuộc họp:", _CHAM, "Nội dung thảo luận:", _CHAM)

    muc = MinutesSectionScanner().quet(mau)

    assert len(muc) == 1
    assert muc[0].nhan == "II. Nội dung cuộc họp"


def test_mau_khong_phai_bien_ban_tra_rong():
    """`[]` là "không nhận ra", để `TemplateFieldParser` lùi về nhánh cũ — không phải lỗi."""
    mau = _mau("HỢP ĐỒNG THUÊ NHÀ", f"Bên A: {_CHAM}", f"Bên B: {_CHAM}")

    assert MinutesSectionScanner().quet(mau) == []


@pytest.mark.parametrize("kieu_dong", ["duoi", "sau_nhan", "noi_tiep"])
def test_moi_kieu_deu_ghi_duoc_bien_jinja_vao_file(kieu_dong: str):
    """Nhận ra mục mà không ghi được biến vào file thì giá trị điền xong bị vứt IM LẶNG — đúng
    lỗ hổng `template_jinja_converter` sinh ra để vá. Kiểm cả ba kiểu, không chỉ kiểu dễ."""
    mau = {
        "duoi": _mau("II. Nội dung cuộc họp:", _CHAM),
        "sau_nhan": _mau(f"Ngày họp: {_CHAM}"),
        "noi_tiep": _mau("I. Thành phần tham dự:", "1. Chủ trì: Ông/Bà Nguyễn Văn A"),
    }[kieu_dong]

    muc = MinutesSectionScanner().quet(mau)
    ban_jinja = chuyen_sang_jinja_theo_vi_tri(mau, [(muc[0].vi_tri, "gia_tri_thu")])

    assert ban_jinja is not None
    van_ban = "\n".join(p.text for p in Document(BytesIO(ban_jinja)).paragraphs)
    assert "{{gia_tri_thu}}" in van_ban


def test_ghi_bien_khong_lam_mat_nhan_goc():
    """Thay chỗ điền chứ không thay cả dòng — nhãn "Ngày họp:" phải còn nguyên trong bản xuất."""
    mau = _mau(f"Ngày họp: {_CHAM}")

    muc = MinutesSectionScanner().quet(mau)
    ban_jinja = chuyen_sang_jinja_theo_vi_tri(mau, [(muc[0].vi_tri, "ngay_hop")])

    van_ban = Document(BytesIO(ban_jinja)).paragraphs[0].text
    assert van_ban.startswith("Ngày họp:")
    assert "…" not in van_ban


# --------------------------------------------------------------- mục lớn / mục nhỏ


def test_muc_cha_nhuong_cho_muc_con_nhan_ra_vai():
    """Hồi quy cho mẫu "biên bản họp hội đồng" (2026-08-26): quét phẳng khiến `I. THÀNH PHẦN
    THAM DỰ:` chiếm mất vai rồi `1. Các thành viên có mặt:` bị loại vì trùng vai — hàng chấm
    dưới nó trống trơn."""
    mau = _mau(
        "I. THÀNH PHẦN THAM DỰ:",
        "1. Các thành viên có mặt:",
        _CHAM,
        "2. Các thành viên vắng mặt:",
        _CHAM,
    )

    muc = MinutesSectionScanner().quet(mau)

    co_mat = [m for m in muc if m.vai is FieldRole.NGUOI_THAM_DU]
    assert len(co_mat) == 1
    assert co_mat[0].nhan == "1. Các thành viên có mặt"
    assert co_mat[0].vi_tri.para_index == 2

    # "vắng mặt" KHÔNG được nhận vai `nguoi_tham_du` (hệ thống chỉ biết ai CÓ nói) nhưng vẫn
    # phải là chỗ điền để người dùng tự gõ — xem `_NHAN_NHAP_TAY`.
    vang_mat = [m for m in muc if m.khoa == "thanh_vien_vang_mat"]
    assert len(vang_mat) == 1
    assert vang_mat[0].vai is None


def test_muc_cha_khong_cuop_hang_cham_cua_muc_con():
    """`II. NỘI DUNG THẢO LUẬN` với qua đầu mục con `1.` để cướp hàng chấm của con làm toàn bộ
    nội dung thảo luận đổ vào ô "Mục đích cuộc họp"."""
    mau = _mau(
        "II. NỘI DUNG THẢO LUẬN",
        "1. Mục đích, chương trình và nội dung họp",
        _CHAM,
        "2. Các vấn đề được thảo luận và biểu quyết tại cuộc họp",
        _CHAM,
    )

    theo_vai = _theo_vai(MinutesSectionScanner().quet(mau))

    assert theo_vai[FieldRole.MUC_DICH].vi_tri.para_index == 2
    assert theo_vai[FieldRole.NOI_DUNG_THAO_LUAN].vi_tri.para_index == 4


def test_muc_cha_giu_quyen_khi_khong_con_nao_nhan_ra_vai():
    """Nhường cho một nhánh con toàn "không nhận ra" là tự bỏ trắng mục vốn điền được — mẫu
    "biên bản chung" có `Chủ trì`/`Thư ký`/`Thành phần khác`, không con nào có vai."""
    mau = _mau(
        "I. Thành phần tham dự:",
        "1. Chủ trì: Ông/Bà …… Chức vụ: ……",
        "3. Thành phần khác:",
        _CHAM,
    )

    muc = MinutesSectionScanner().quet(mau)

    assert len(muc) == 1
    assert muc[0].nhan == "I. Thành phần tham dự"
    assert muc[0].vi_tri.para_index == 3


def test_muc_cha_giu_quyen_khi_co_hang_cham_ngay_duoi_no():
    """Người soạn mẫu chừa hàng chấm ngay dưới nhãn tức là nhãn đó LÀ chỗ điền, không phải hộp
    — cha không được nhường mất chỗ điền đang có sẵn."""
    mau = _mau("II. Nội dung cuộc họp:", _CHAM, "Nội dung thảo luận:", _CHAM)

    muc = MinutesSectionScanner().quet(mau)

    assert len(muc) == 1
    assert muc[0].nhan == "II. Nội dung cuộc họp"
    assert muc[0].vi_tri.para_index == 1


def test_muc_cha_khong_voi_sang_pham_vi_cua_muc_khac():
    """Phạm vi mục (`ket_thuc`) là thứ chặn, không phải khoảng cách cố định: hàng chấm của
    `II.` không bao giờ được `I.` lấy."""
    mau = _mau("I. Thành phần tham dự:", "II. Nội dung cuộc họp:", _CHAM)

    theo_vai = _theo_vai(MinutesSectionScanner().quet(mau))

    assert theo_vai[FieldRole.NOI_DUNG_THAO_LUAN].vi_tri.para_index == 2
    assert theo_vai[FieldRole.NGUOI_THAM_DU].kieu == KIEU_NOI_TIEP


def test_cap_muc_doc_tu_kieu_danh_so():
    """Số La Mã là mục lớn, số Ả Rập là mục nhỏ, nhãn trần là cấp trong cùng — không cấu hình."""
    s = MinutesSectionScanner()

    assert s._cap_muc("I. Thành phần tham dự") == CAP_LA_MA
    assert s._cap_muc("1. Các thành viên có mặt") == CAP_A_RAP
    assert s._cap_muc("Quyết định") == CAP_NHAN_TRAN


def test_nhan_ra_cach_viet_dai_cua_mau_phap_ly():
    """Mẫu pháp lý thật viết dài hơn bộ từ khoá ngắn — không có alias thì cả ba mục này rơi
    hết vào "không nhận ra"."""
    s = MinutesSectionScanner()

    assert s._vai_tu_nhan("5. Các quyết định đã được thông qua") is FieldRole.QUYET_DINH
    assert s._vai_tu_nhan("1. Mục đích, chương trình và nội dung họp") is FieldRole.MUC_DICH
    assert (
        s._vai_tu_nhan("2. Các vấn đề được thảo luận và biểu quyết tại cuộc họp")
        is FieldRole.NOI_DUNG_THAO_LUAN
    )


# ------------------------------------------------- mốc thời gian giữa câu (2026-08-26)


def test_dien_moc_thoi_gian_o_cau_mo_dau():
    """Câu mở đầu chuẩn của mọi biên bản hành chính VN. Bộ quét theo nhãn không thấy được vì
    đây không phải MỤC mà là chỗ trống giữa câu văn — bỏ qua thì mẫu nào cũng còn một loạt ô
    trống ngay dòng đầu."""
    mau = _mau("Hôm nay, vào lúc ….… giờ …… ngày ….. tháng ….. năm ….. tại trụ sở")

    theo_vai = _theo_vai(MinutesSectionScanner().quet(mau))

    assert {FieldRole.GIO, FieldRole.NGAY, FieldRole.THANG, FieldRole.NAM} <= set(theo_vai)


def test_so_dung_truoc_gio_nhung_dung_sau_ngay():
    """Tiếng Việt viết "8 giờ" (số TRƯỚC) nhưng "ngày 26" (số SAU). Áp một luật cho cả năm đơn
    vị thì mọi giá trị lệch đúng một ô — đo được: "hồi 26 ngày 08 tháng 2026 năm ……"."""
    text = "vào lúc …… giờ …… ngày ….. tháng ….. năm ….."
    mau = _mau(text)

    theo_vai = _theo_vai(MinutesSectionScanner().quet(mau))

    # Ô của "giờ" phải nằm TRƯỚC chữ "giờ"; ô của "ngày" phải nằm SAU chữ "ngày".
    assert theo_vai[FieldRole.GIO].vi_tri.end <= text.index("giờ")
    assert theo_vai[FieldRole.NGAY].vi_tri.start >= text.index("ngày") + len("ngày")


def test_nhan_ra_gio_khi_mau_bo_han_chu_gio():
    """"vào hồi ……. ngày ……" — rất nhiều mẫu bỏ chữ "giờ", chỗ trống của giờ chỉ nhận ra được
    bằng chữ "hồi" đứng ngay trước."""
    mau = _mau("Hôm nay vào hồi ……. ngày …… tháng …… năm …….")

    theo_vai = _theo_vai(MinutesSectionScanner().quet(mau))

    assert FieldRole.GIO in theo_vai
    assert theo_vai[FieldRole.NGAY].vi_tri.start > theo_vai[FieldRole.GIO].vi_tri.end


def test_chi_dien_moc_thoi_gian_dau_tien():
    """Biên bản còn câu kết ("Cuộc họp kết thúc vào lúc …… giờ ……") mang mốc thời gian KHÁC —
    điền giờ bắt đầu vào đó là sai sự thật, để trống cho thư ký."""
    mau = _mau(
        "Hôm nay, vào lúc ….… giờ …… ngày ….. tháng ….. năm …..",
        "Cuộc họp kết thúc vào lúc ….. giờ ….. ngày …. tháng ….. năm ……",
    )

    muc = [m for m in MinutesSectionScanner().quet(mau) if m.vai is FieldRole.GIO]

    assert len(muc) == 1
    assert muc[0].vi_tri.para_index == 0


def test_giu_nguyen_chu_don_vi_va_dau_cach():
    """Thay cả cụm "……. ngày" (gồm chữ và dấu cách) làm câu mở đầu mất nghĩa: "ngày 08tháng"."""
    mau = _mau("Hôm nay, vào lúc ….… giờ …… ngày ….. tháng ….. năm …..")

    muc = MinutesSectionScanner().quet(mau)
    ban_jinja = chuyen_sang_jinja_theo_vi_tri(
        mau, [(m.vi_tri, m.vai.value) for m in muc]
    )
    ra = DocumentExporter().xuat_docx(
        ban_jinja,
        {"gio": "20", "phut": "", "ngay": "26", "thang": "08", "nam": "2026"},
        la_ban_nhap=False,
    )

    van_ban = Document(BytesIO(ra)).paragraphs[0].text
    assert "ngày 26 tháng 08 năm 2026" in van_ban
    assert "20 giờ" in van_ban


def test_bo_can_deu_cho_gia_tri_nhieu_dong():
    """Word KÉO GIÃN mọi dòng kết thúc bằng `<w:br/>` khi đoạn căn đều — "- SPEAKER_00" 12 ký
    tự bị dàn kín 16cm (lỗi người dùng báo 2026-08-26)."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    doc.add_paragraph("II. Nội dung cuộc họp:").alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    doc.add_paragraph(_CHAM).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    doc.add_paragraph("Câu văn thường giữ nguyên căn đều.").alignment = (
        WD_ALIGN_PARAGRAPH.JUSTIFY
    )
    buf = BytesIO()
    doc.save(buf)
    mau = buf.getvalue()

    muc = MinutesSectionScanner().quet(mau)
    ban_jinja = chuyen_sang_jinja_theo_vi_tri(
        mau,
        [(m.vi_tri, "noi_dung_thao_luan") for m in muc],
        khoa_nhieu_dong={"noi_dung_thao_luan"},
    )

    doan = Document(BytesIO(ban_jinja)).paragraphs
    assert doan[1].alignment == WD_ALIGN_PARAGRAPH.LEFT, "đoạn nhận danh sách phải bỏ căn đều"
    assert doan[2].alignment == WD_ALIGN_PARAGRAPH.JUSTIFY, "đoạn khác giữ nguyên"


# --------------------------------------------- trường nhập tay (2026-08-26)


def test_nhan_ra_cho_dien_khong_co_nguon_de_nguoi_dung_go():
    """"Giữ chức vụ", "Tại ..." — hệ thống không có dữ liệu, nhưng KHÔNG nhận ra thì màn HITL
    không hiện ô nhập nào và người dùng chẳng có đường nào điền."""
    mau = _mau("Giữ chức vụ: ………………", "Tại ……………………………")

    theo_khoa = {m.khoa: m for m in MinutesSectionScanner().quet(mau)}

    assert theo_khoa["chuc_vu"].vai is None
    assert theo_khoa["dia_diem"].vai is None


def test_nhan_va_cho_dien_cung_dong_khong_co_dau_hai_cham():
    """"CÔNG TY …………" — phần đầu biên bản hay viết kiểu này; không xử lý thì ô rơi vào "bỏ
    qua" dù nhãn đã nhận ra được."""
    mau = _mau("CÔNG TY ……………………………………")

    muc = MinutesSectionScanner().quet(mau)

    assert len(muc) == 1
    assert muc[0].khoa == "ten_to_chuc"
    # Nhãn hiển thị bỏ đuôi dấu chấm cho người dùng dễ đọc ở màn HITL.
    assert muc[0].nhan == "CÔNG TY"
    # Chỉ thay đúng cụm dấu chấm, giữ nguyên chữ "CÔNG TY".
    assert muc[0].vi_tri.start == len("CÔNG TY ")


def test_truong_nhap_tay_khong_lam_muc_cha_nhuong_quyen():
    """Con chỉ là chỗ nhập tay thì cha VẪN giữ quyền điền dữ liệu thật của mình — nhường ở đây
    là đánh đổi một mục có dữ liệu lấy một ô trống."""
    mau = _mau("I. Thành phần tham dự:", "1. Chủ trì:", _CHAM)

    theo_vai = _theo_vai(MinutesSectionScanner().quet(mau))

    assert FieldRole.NGUOI_THAM_DU in theo_vai


def test_nhan_nguyen_van_mau_1_9_deu_nhan_ra_duoc() -> None:
    """Mẫu 1.9 (Phụ lục III NĐ 30/2020) là biểu mẫu do chính Chính phủ ban hành, nên là mẫu
    người dùng tải về nhiều nhất — nhãn của nó PHẢI khớp bộ từ khoá.

    Ba nhãn dưới đây có dấu ngoặc hoặc quá dài nên trước đây trượt hết: đo trên chính file
    `Mau-1_9-mau-bien-ban_.doc` ngày 2026-08-27, hệ thống chỉ nhận ra 6/12 chỗ điền và bỏ sót
    đúng phần quan trọng nhất (chủ trì, thư ký, nội dung cuộc họp).

    Tên cuộc họp vẫn KHÔNG nhận ra được, và đó là giới hạn thật chứ không phải thiếu sót: mẫu
    gốc để nó là một hàng dấu chấm trần, không có nhãn nào để mà khớp.
    """
    muc = MinutesSectionScanner().quet(
        _mau(
            "Thời gian bắt đầu: " + _CHAM,
            "Địa điểm: " + _CHAM,
            "Thành phần tham dự: " + _CHAM,
            "Chủ trì (chủ tọa): " + _CHAM,
            "Thư ký (người ghi biên bản): " + _CHAM,
            "Nội dung (theo diễn biến cuộc họp/hội nghị/hội thảo):",
            _CHAM,
        )
    )
    nhap_tay = {m.khoa for m in muc if m.khoa}
    vai = {m.vai.value for m in muc if m.vai is not None}

    assert "chu_tri" in nhap_tay
    assert "thu_ky" in nhap_tay
    assert "dia_diem" in nhap_tay
    assert FieldRole.NOI_DUNG_THAO_LUAN.value in vai
    assert FieldRole.NGUOI_THAM_DU.value in vai
    assert FieldRole.NGAY_HOP.value in vai


def _mau_co_bang(*dong_trong_o: str) -> bytes:
    """Mẫu có một bảng 1x2; chỗ điền nằm trong ô bên phải."""
    document = Document()
    document.add_paragraph("BIÊN BẢN HỌP")
    bang = document.add_table(rows=1, cols=2)
    bang.rows[0].cells[0].paragraphs[0].text = "Đơn vị"
    o = bang.rows[0].cells[1]
    o.paragraphs[0].text = dong_trong_o[0]
    for text in dong_trong_o[1:]:
        o.add_paragraph(text)
    out = BytesIO()
    document.save(out)
    return out.getvalue()


def test_quet_duoc_cho_dien_nam_trong_o_bang() -> None:
    """Mẫu biên bản đời thật hay xếp phần đầu vào bảng để canh cột. Bộ quét chỉ đọc
    `document.paragraphs` thì toàn bộ chỗ điền trong bảng biến mất mà không báo gì."""
    muc = MinutesSectionScanner().quet(
        _mau_co_bang(f"Địa điểm: {_CHAM}", f"Chủ trì: {_CHAM}")
    )

    trong_bang = [m for m in muc if m.vi_tri.table_index is not None]
    assert {m.khoa for m in trong_bang} == {"dia_diem", "chu_tri"}
    for m in trong_bang:
        assert m.vi_tri.table_index == 0
        assert m.vi_tri.row == 0
        assert m.vi_tri.col == 1


def test_gia_tri_dien_dung_vao_o_bang() -> None:
    """Quét ra toạ độ là một chuyện, ghi được vào đúng ô lại là chuyện khác — nếu
    `chuyen_sang_jinja_theo_vi_tri` không định vị lại được thì giá trị bị vứt im lặng."""
    mau = _mau_co_bang(f"Địa điểm: {_CHAM}")
    muc = MinutesSectionScanner().quet(mau)
    trong_bang = [m for m in muc if m.vi_tri.table_index is not None]
    assert len(trong_bang) == 1

    jinja = chuyen_sang_jinja_theo_vi_tri(mau, [(trong_bang[0].vi_tri, "dia_diem")])
    assert jinja is not None

    ra = DocumentExporter().xuat_docx(
        jinja, {"dia_diem": "Phòng họp A"}, la_ban_nhap=False
    )
    o = Document(BytesIO(ra)).tables[0].rows[0].cells[1]
    text = "\n".join(p.text for p in o.paragraphs)
    assert "Phòng họp A" in text
    assert "{{" not in text
    # Nhãn phải còn nguyên, và có khoảng trắng ngăn cách chứ không dính vào dấu hai chấm.
    assert "Địa điểm: Phòng họp A" in text


def test_o_bang_gop_khong_bi_quet_hai_lan() -> None:
    """Ô gộp xuất hiện lại ở mọi hàng/cột nó trải qua; quét lại là sinh hai trường trỏ về
    cùng một chỗ, rồi hai giá trị ghi đè nhau."""
    document = Document()
    bang = document.add_table(rows=2, cols=2)
    o = bang.cell(0, 0).merge(bang.cell(0, 1))
    o.paragraphs[0].text = f"Địa điểm: {_CHAM}"
    out = BytesIO()
    document.save(out)

    muc = MinutesSectionScanner().quet(out.getvalue())
    assert [m.khoa for m in muc].count("dia_diem") == 1
