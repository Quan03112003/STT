"""Quét MỤC của mẫu biên bản `.docx` theo NHÃN tiếng Việt — tất định, không gọi LLM.

=== VÌ SAO CÓ MODULE NÀY ===

Mẫu biên bản đời thật (người dùng tải từ mạng, phòng hành chính phát) KHÔNG có biến Jinja
`{{ten_bien}}` nào — chỉ có nhãn tiếng Việt và một hàng dấu chấm. Với mẫu đó:

  * nhánh Jinja của `TemplateFieldParser` trả `[]` (không có biến nào để liệt kê);
  * nhánh heuristic (`PlaceholderScanner` + LLM đặt tên) bị khoá sau cờ
    `enable_heuristic_template_parse=False`, và khi bật thì đo được ba lớp lỗi: tên biến đổi
    giữa hai lần parse (mất dữ liệu HITL đã sửa), `is_placeholder` loại nhầm mục dài, và
    `vai_goi_y` gán sai vai.

Kết quả: người dùng upload mẫu thật thì màn "Tạo tài liệu từ mẫu" báo *0 trường* — không có gì
để điền. Module này vá đúng lỗ đó bằng cách hỏi một câu khác:

  luồng cũ hỏi  "chỗ nào có dấu chấm để điền?"  -> phải đoán chỗ đó tên là gì
  luồng này hỏi "mẫu này có những MỤC gì?"      -> nhãn mục CHÍNH LÀ tên

Nhãn mục trong biên bản tiếng Việt ("Nội dung cuộc họp", "Thành phần tham dự", "Kết luận cuộc
họp") vốn đã nằm sẵn trong bộ từ khoá `_VAI_THEO_KEY` của `minutes_field_resolver` — nên khớp
được TẤT ĐỊNH, không cần ai đoán. Dấu `……` trở thành KHÔNG bắt buộc: mục để trống hoàn toàn
vẫn nhận ra được vì nhãn vẫn còn đó.

=== MỤC LỚN CHIA PHẦN CHO MỤC CON ===

Biên bản hành chính VN lồng hai cấp, và cấp ngoài thường là CÁI HỘP chứ không phải chỗ điền:

    II. NỘI DUNG THẢO LUẬN                 <- hộp: gom nghĩa, không có chỗ điền riêng
        1. Mục đích, chương trình họp      <- chỗ điền thật, vai `muc_dich`
           …………
        2. Các vấn đề được thảo luận       <- chỗ điền thật, vai `noi_dung_thao_luan`
           …………
        3. Ý kiến phát biểu từng thành viên<- chỗ điền thật, CHƯA có vai -> để trống
        5. Các quyết định đã được thông qua <- chỗ điền thật, vai `quyet_dinh`

Vì vậy module quét HAI LƯỢT chứ không quét phẳng:

  lượt 1 — dựng CÂY mục từ kiểu đánh số (`_dung_cay`): số La Mã `I.` là cấp 1, số Ả Rập `1.`
           là cấp 2, nhãn trần `Quyết định:` là cấp 3. Cấp đọc thẳng từ thứ người soạn mẫu đã
           gõ, không cần cấu hình nào.
  lượt 2 — duyệt cây (`_gan_vai`): mục cha CHIA PHẦN cho con — hễ trong nhánh con có mục nào
           khớp được vai thì cha NHƯỜNG hẳn, để mỗi con tự nhận đúng vai của nó.

Quét phẳng (bản đầu) đo được hai lỗi trên mẫu "biên bản họp hội đồng" (2026-08-26):
  * `I. THÀNH PHẦN THAM DỰ:` chiếm mất vai `nguoi_tham_du`, khiến `1. Các thành viên có mặt:`
    bị loại vì "trùng vai" — hàng chấm dưới nó trống trơn;
  * `II. NỘI DUNG THẢO LUẬN` với qua đầu mục con `1.` để cướp hàng chấm của con, làm toàn bộ
    nội dung thảo luận đổ vào ô "Mục đích cuộc họp".

Cha CHỈ nhường khi con thật sự nhận ra được vai. Nhường cho một nhánh con toàn "không nhận ra"
là tự bỏ trắng mục mà mình vốn điền được — đo trên mẫu "biên bản chung": `I. Thành phần tham
dự:` có ba con `Chủ trì` / `Thư ký` / `Thành phần khác`, không con nào có vai, nên cha phải
giữ quyền điền, nếu không danh sách người dự mất trắng.

=== NEO VỊ TRÍ ===

Bỏ được dấu chấm nhưng KHÔNG bỏ được việc neo vị trí: không biết ghi vào paragraph nào thì giá
trị điền xong bị vứt im lặng (đúng lỗ hổng mà `template_jinja_converter` sinh ra để vá). Vì thế
mỗi mục trả về kèm `PlaceholderPosition` tất định — cùng kiểu dữ liệu `PlaceholderScanner`
dùng, để `chuyen_sang_jinja_theo_vi_tri` ghi `{{field_key}}` vào đúng chỗ mà không phải thêm
đường xuất file nào mới.

Ba hình dạng gặp trong mẫu thật, phân biệt bằng chính hình dạng chứ không bằng cấu hình:

    "II. Nội dung cuộc họp:"      + dòng kế toàn dấu chấm  -> ghi ĐÈ dòng kế      (DUOI)
    "Ngày họp: …………"              dấu chấm ngay sau nhãn   -> thay phần sau ":"   (SAU_NHAN)
    "I. Thành phần tham dự:"      không có chỗ chấm nào    -> ghi NỐI vào cuối    (NOI_TIEP)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from io import BytesIO

from docx import Document
from docx.text.paragraph import Paragraph

from src.agents.nodes.placeholder_scanner import PlaceholderPosition
from src.core.logging import get_logger
from src.services.minutes_field_resolver import (
    FieldRole,
    chuan_hoa_field_key,
    vai_cua_field_key,
)

logger = get_logger(__name__)

# Chỉ toàn dấu chấm/gạch dưới/khoảng trắng — tức là một CHỖ ĐIỀN, không phải văn bản thật.
# Chuỗi rỗng cũng khớp (mục có nhãn nhưng chưa có hàng chấm nào bên dưới).
_CHI_DAU_CHAM = re.compile(r"^[\s.…_·\-–—]*$")

# Số thứ tự đứng đầu nhãn mục. Hai nhóm tách RIÊNG vì chính kiểu đánh số cho biết cấp của mục.
_SO_LA_MA = re.compile(r"^\s*[IVXLivxl]+\s*[.)]\s*")
_SO_A_RAP = re.compile(r"^\s*\d+\s*[.)]\s*")

# Chỗ trống nằm GIỮA CÂU của mốc thời gian: "Hôm nay vào hồi …… giờ …… ngày …… tháng ……".
# Đây là câu mở đầu chuẩn của mọi biên bản hành chính VN, và là phần lớn số ô trống mà bộ quét
# theo nhãn bỏ sót — chúng không phải MỤC, mà là chỗ trống giữa một câu văn.
#
# Vị trí của con số so với chữ đơn vị KHÁC NHAU theo từng đơn vị, đúng như tiếng Việt viết:
#     "8 giờ 30 phút"            -> số đứng TRƯỚC  chữ  ("…… giờ")
#     "ngày 26 tháng 8 năm 2026" -> số đứng SAU    chữ  ("ngày ……")
# Áp một luật cho cả năm đơn vị thì mọi giá trị lệch đúng một ô — đo được 2026-08-26:
# "hồi 26 ngày 08 tháng 2026 năm ……".
_CHO_TRONG_TRUOC_DON_VI = re.compile(
    r"([.…_]{2,})\s*(giờ|phút)(?![\wÀ-ỹ])", re.IGNORECASE
)
_CHO_TRONG_SAU_DON_VI = re.compile(
    r"(?<![\wÀ-ỹ])(ngày|tháng|năm)\s*([.…_]{2,})", re.IGNORECASE
)
# Rất nhiều mẫu viết "vào hồi ……. ngày ……" — bỏ hẳn chữ "giờ", nên chỗ trống của giờ chỉ nhận
# ra được bằng chữ "hồi"/"lúc" đứng ngay trước nó.
_CHO_TRONG_SAU_HOI = re.compile(r"(?:hồi|lúc)\s*([.…_]{2,})", re.IGNORECASE)

# Cụm dấu chấm nằm CUỐI dòng, ngay sau nhãn ("CÔNG TY …………", "Tại ……………").
_CHAM_CUOI_DONG = re.compile(r"[.…_]{2,}\s*$")

# Hàng chấm ĐẦU TIÊN sau dấu hai chấm — chỗ thật sự để điền.
#
# Trước đây phần sau dấu hai chấm bị thay TRỌN, hỏng ngay khi dòng còn chữ khác: nhãn
# "Số:.../BB-...3..." của Mẫu 1.9 sẽ mất luôn "/BB-...", ra "Số:07" thay vì "Số:07/BB-VP".
# Thay đúng hàng chấm thì mọi thứ quanh nó giữ nguyên, và với dòng chỉ có chấm (đa số) thì
# kết quả không khác gì trước.
_HANG_CHAM = re.compile(r"[.…_]{2,}")

# Nhãn CÓ chỗ điền nhưng hệ thống KHÔNG có nguồn dữ liệu nào — nhận ra để người dùng gõ MỘT
# LẦN ở màn HITL rồi hệ thống ghi vào file, thay vì bỏ trắng và bắt họ mở Word sửa tay.
# Không nhận ra thì màn HITL không hiện ô nhập nào cả, tức người dùng không có đường nào để
# điền — đúng phản hồi 2026-08-26 ("Giữ chức vụ, tại trụ sở Công ty… để người dùng nhập").
#
# Tập ĐÓNG và tất định, không đoán mò: chỉ những nhãn thật sự hay gặp trong biên bản hành chính
# VN. Nhãn lạ vẫn bị bỏ qua như cũ — thà thiếu một ô còn hơn dựng ra một rừng trường rác.
_NHAN_NHAP_TAY: dict[str, str] = {
    "giu_chuc_vu": "chuc_vu",
    "chuc_vu": "chuc_vu",
    "dia_diem": "dia_diem",
    "dia_diem_hop": "dia_diem",
    "dia_chi": "dia_diem",
    "tai": "dia_diem",
    "tai_tru_so": "dia_diem",
    "tai_tru_so_cong_ty": "dia_diem",
    "cong_ty": "ten_to_chuc",
    "ten_cong_ty": "ten_to_chuc",
    "don_vi": "ten_to_chuc",
    "co_quan": "ten_to_chuc",
    "co_quan_don_vi": "ten_to_chuc",
    "so": "so_van_ban",
    "so_van_ban": "so_van_ban",
    "v_v": "ve_viec",
    "ve_viec": "ve_viec",
    "chu_tri": "chu_tri",
    "chu_toa": "chu_tri",
    "nguoi_chu_tri": "chu_tri",
    # Dạng có ngoặc là nhãn NGUYÊN VĂN của Mẫu 1.9 (Phụ lục III NĐ 30/2020) — mẫu do chính
    # Chính phủ ban hành, gặp nhiều nhất trong thực tế. Thiếu hai dòng này thì file mẫu chuẩn
    # tải từ trang Chính phủ về chỉ nhận ra 6/12 chỗ điền (đo 2026-08-27).
    "chu_tri_chu_toa": "chu_tri",
    "thu_ky": "thu_ky",
    "nguoi_ghi_bien_ban": "thu_ky",
    "thu_ky_nguoi_ghi_bien_ban": "thu_ky",
    "cac_thanh_vien_vang_mat": "thanh_vien_vang_mat",
    "thanh_vien_vang_mat": "thanh_vien_vang_mat",
    "thanh_phan_vang_mat": "thanh_vien_vang_mat",
}

_DON_VI_THOI_GIAN: dict[str, FieldRole] = {
    "giờ": FieldRole.GIO,
    "phút": FieldRole.PHUT,
    "ngày": FieldRole.NGAY,
    "tháng": FieldRole.THANG,
    "năm": FieldRole.NAM,
}

# Nhãn phải là NHÃN, không phải một câu văn dài tình cờ có dấu hai chấm. 60 ký tự đủ rộng cho
# "Các vấn đề được thảo luận và biểu quyết tại cuộc họp" (52) mà vẫn loại được câu văn.
_DAI_NHAN_TOI_DA = 60

CAP_LA_MA = 1
CAP_A_RAP = 2
CAP_NHAN_TRAN = 3

KIEU_DUOI = "duoi"
KIEU_SAU_NHAN = "sau_nhan"
KIEU_NOI_TIEP = "noi_tiep"


@dataclass(frozen=True, slots=True)
class MucNhanDien:
    """Một mục của mẫu đã nhận ra, kèm chỗ ghi giá trị vào."""

    # `None` = nhận ra chỗ điền nhưng hệ thống KHÔNG có dữ liệu cho nó; `khoa` cho biết tên
    # trường để màn HITL hiện ô nhập tay. Xem `_NHAN_NHAP_TAY`.
    vai: FieldRole | None
    # Nhãn NGUYÊN VĂN trong mẫu ("IV. Kết luận cuộc họp") — dùng làm `label` ở màn HITL #2, để
    # người dùng đối chiếu được với file Word của họ thay vì đọc một `field_key` máy sinh.
    nhan: str
    vi_tri: PlaceholderPosition
    kieu: str
    khoa: str = ""


@dataclass(slots=True)
class NhanhMuc:
    """Một nút của cây mục (lượt 1). `con` rỗng nghĩa là mục lá — chỗ điền thật."""

    para_index: int
    nhan: str
    phan_sau: str
    cap: int
    vai: FieldRole | None
    # Nhãn không có vai nhưng nằm trong `_NHAN_NHAP_TAY` -> vẫn là chỗ điền, chỉ là người
    # dùng tự gõ. Tách khỏi `vai` vì hai thứ đi hai đường khác nhau ở `_gan_vai`.
    khoa_nhap_tay: str = ""
    con: list["NhanhMuc"] = field(default_factory=list)
    # Paragraph đầu tiên KHÔNG còn thuộc mục này (mục kế tiếp cùng cấp hoặc cao hơn). Đây là
    # thứ cho phép mục cha lấy hàng dấu chấm nằm dưới một mục con của chính nó mà vẫn không
    # bao giờ với sang mục khác — xem `_tim_hang_cham_trong_pham_vi`.
    ket_thuc: int = 0

    def co_vai_trong_nhanh_con(self) -> bool:
        """Nhánh con có mục nào khớp được vai không — điều kiện để mục cha NHƯỜNG."""
        return any(c.vai is not None or c.co_vai_trong_nhanh_con() for c in self.con)


class MinutesSectionScanner:
    """Không giữ state giữa các lần gọi — tạo mới mỗi lần dùng, cùng quy ước
    `PlaceholderScanner`/`TemplateFieldParser`.
    """

    def quet(self, docx_bytes: bytes) -> list[MucNhanDien]:
        """Trả các mục nhận ra, theo thứ tự tài liệu. `[]` nghĩa là mẫu không phải biên bản
        theo bộ từ khoá đang có — người gọi lùi về nhánh cũ, KHÔNG coi là lỗi.
        """
        document = Document(BytesIO(docx_bytes))
        ket_qua: list[MucNhanDien] = []
        # Dùng CHUNG cho mọi khối: một vai chỉ được nhận đúng một lần trong cả tài liệu, nếu
        # không thì "Địa điểm" ở thân bài và "Địa điểm" trong ô bảng cùng đòi một trường.
        da_co_vai: set[FieldRole] = set()
        da_co_khoa: set[str] = set()

        # Thân bài quét TRƯỚC để nó thắng khi trùng vai — chỗ điền thật của biên bản nằm ở
        # thân bài, còn bảng thường chỉ là khối tiêu đề và khối chữ ký.
        ket_qua.extend(self._quet_khoi(document.paragraphs, None, da_co_vai, da_co_khoa))

        # Ô bảng quét như những tài liệu con RỜI NHAU, không nối vào cây mục của thân bài:
        # cách đánh số ("1.", "I.") trong một ô không có quan hệ cha-con gì với thân bài, gộp
        # chung vào một cây là dựng ra quan hệ không có thật.
        da_quet: set[int] = set()
        for chi_so_bang, bang in enumerate(document.tables):
            for chi_so_hang, hang in enumerate(bang.rows):
                for chi_so_cot, o in enumerate(hang.cells):
                    # Ô gộp (merge) xuất hiện lại ở mọi hàng/cột nó trải qua — quét lại là
                    # sinh trùng trường trỏ về cùng một chỗ.
                    if id(o._tc) in da_quet:
                        continue
                    da_quet.add(id(o._tc))
                    ket_qua.extend(
                        self._quet_khoi(
                            o.paragraphs,
                            (chi_so_bang, chi_so_hang, chi_so_cot),
                            da_co_vai,
                            da_co_khoa,
                        )
                    )

        ket_qua.sort(key=_khoa_vi_tri)

        logger.info(
            "MinutesSectionScanner: nhận ra %d chỗ điền (%d bảng, 0 lần gọi LLM)",
            len(ket_qua),
            len(document.tables),
        )
        return ket_qua

    def _quet_khoi(
        self,
        doan: list[Paragraph],
        toa_do_o: tuple[int, int, int] | None,
        da_co_vai: set[FieldRole],
        da_co_khoa: set[str],
    ) -> list[MucNhanDien]:
        """Quét MỘT khối paragraph liền mạch: thân bài (`toa_do_o=None`) hoặc một ô bảng.

        `_gan_vai` và `_quet_moc_thoi_gian` chỉ biết chỉ số paragraph trong danh sách được
        đưa vào, nên toạ độ bảng gắn vào SAU — `_tim_paragraph` bên
        `template_jinja_converter` vốn đã biết định vị theo `(table_index, row, col,
        para_index)`, hạ tầng có sẵn từ `PlaceholderScanner`, chỉ là bộ quét mục chưa dùng.
        """
        if not doan:
            return []

        cay = self._dung_cay(doan)
        ket_qua: list[MucNhanDien] = []
        self._gan_vai(
            doan, cay, ket_qua, da_dung=set(), da_co_vai=da_co_vai, da_co_khoa=da_co_khoa
        )
        ket_qua.extend(self._quet_moc_thoi_gian(doan, da_co_vai))

        if toa_do_o is None:
            return ket_qua

        chi_so_bang, hang, cot = toa_do_o
        return [
            replace(
                muc,
                vi_tri=replace(
                    muc.vi_tri, table_index=chi_so_bang, row=hang, col=cot
                ),
            )
            for muc in ket_qua
        ]

    # ----------------------------------------- mốc thời gian nằm giữa câu

    def _quet_moc_thoi_gian(
        self, doan: list[Paragraph], da_co_vai: set[FieldRole]
    ) -> list[MucNhanDien]:
        """Điền "Hôm nay vào hồi …… giờ …… ngày …… tháng …… năm ……".

        Bộ quét theo nhãn không thấy được mấy ô này: chúng không phải MỤC, mà là chỗ trống giữa
        một câu văn, và "nhãn" của chúng đứng NGAY SAU (chữ "giờ", "ngày"...). Bỏ qua thì mẫu
        nào cũng còn một loạt ô trống ngay dòng đầu — đúng phản hồi người dùng 2026-08-26.

        CHỈ lấy lần xuất hiện ĐẦU TIÊN của mỗi đơn vị trong tài liệu. Biên bản còn một câu kết
        ("Cuộc họp kết thúc vào lúc …… giờ …… ngày ……") dùng lại đúng mấy chữ đó nhưng mang
        mốc thời gian KHÁC — điền giờ bắt đầu vào đó là sai sự thật, nên để trống cho thư ký.
        """
        ket_qua: list[MucNhanDien] = []
        for i, paragraph in enumerate(doan):
            text = paragraph.text
            # (đầu-dấu-chấm, cuối-dấu-chấm, vai, nhãn hiển thị). Chỉ lấy đúng cụm dấu chấm:
            # chữ "giờ"/"ngày" và dấu cách quanh nó là văn bản THẬT của mẫu, xoá đi thì câu mở
            # đầu mất nghĩa ("ngày 08tháng 2026năm").
            khop_theo_vi_tri: list[tuple[int, int, FieldRole, str]] = []

            for khop in _CHO_TRONG_TRUOC_DON_VI.finditer(text):
                khop_theo_vi_tri.append(
                    (
                        khop.start(1),
                        khop.end(1),
                        _DON_VI_THOI_GIAN[khop.group(2).lower()],
                        khop.group(0).strip(),
                    )
                )
            for khop in _CHO_TRONG_SAU_DON_VI.finditer(text):
                khop_theo_vi_tri.append(
                    (
                        khop.start(2),
                        khop.end(2),
                        _DON_VI_THOI_GIAN[khop.group(1).lower()],
                        khop.group(0).strip(),
                    )
                )
            for khop in _CHO_TRONG_SAU_HOI.finditer(text):
                khop_theo_vi_tri.append(
                    (khop.start(1), khop.end(1), FieldRole.GIO, khop.group(0).strip())
                )

            for bat_dau, ket_thuc, vai, nhan in sorted(khop_theo_vi_tri):
                if vai in da_co_vai:
                    continue
                da_co_vai.add(vai)
                ket_qua.append(
                    MucNhanDien(
                        vai=vai,
                        nhan=f"{nhan} (dòng {i + 1})",
                        vi_tri=PlaceholderPosition(
                            para_index=i, start=bat_dau, end=ket_thuc
                        ),
                        kieu=KIEU_SAU_NHAN,
                    )
                )
        return ket_qua

    # ------------------------------------------------- lượt 1: dựng cây mục

    def _dung_cay(self, doan: list[Paragraph]) -> list[NhanhMuc]:
        """Mọi dòng trông như nhãn mục -> một nút, lồng theo cấp đánh số.

        Dùng ngăn xếp thay vì đệ quy: mẫu Word là danh sách phẳng có đánh số, không phải cây
        thật, nên duyệt một lượt rồi đẩy/rút theo cấp là đủ và không có nguy cơ sai thứ tự.
        """
        goc: list[NhanhMuc] = []
        ngan_xep: list[NhanhMuc] = []

        for i, paragraph in enumerate(doan):
            nhan, phan_sau = self._tach_nhan(paragraph.text)
            if nhan is None:
                continue

            nut = NhanhMuc(
                para_index=i,
                nhan=nhan,
                phan_sau=phan_sau,
                cap=self._cap_muc(nhan),
                vai=self._vai_tu_nhan(nhan),
                khoa_nhap_tay=self._khoa_nhap_tay(nhan),
            )

            while ngan_xep and ngan_xep[-1].cap >= nut.cap:
                ngan_xep.pop()

            if ngan_xep:
                ngan_xep[-1].con.append(nut)
            else:
                goc.append(nut)
            ngan_xep.append(nut)

        self._danh_dau_pham_vi(goc, len(doan))
        return goc

    @classmethod
    def _danh_dau_pham_vi(cls, goc: list[NhanhMuc], het_tai_lieu: int) -> None:
        """Gán `ket_thuc` cho mọi nút: mục kết thúc ngay trước mục kế tiếp CÙNG CẤP hoặc CAO
        HƠN. Duyệt phẳng theo thứ tự tài liệu vì phạm vi chỉ phụ thuộc thứ tự + cấp.
        """
        phang: list[NhanhMuc] = []

        def gom(ds: list[NhanhMuc]) -> None:
            for nut in ds:
                phang.append(nut)
                gom(nut.con)

        gom(goc)
        phang.sort(key=_khoa_para)

        for vi_tri, nut in enumerate(phang):
            nut.ket_thuc = het_tai_lieu
            for sau in phang[vi_tri + 1 :]:
                if sau.cap <= nut.cap:
                    nut.ket_thuc = sau.para_index
                    break

    # --------------------------------------- lượt 2: cha chia phần cho con

    def _gan_vai(
        self,
        doan: list[Paragraph],
        nut_list: list[NhanhMuc],
        ket_qua: list[MucNhanDien],
        *,
        da_dung: set[int],
        da_co_vai: set[FieldRole],
        da_co_khoa: set[str],
    ) -> None:
        """Duyệt cây theo thứ tự tài liệu, cha nhường con khi con nhận ra được vai."""
        for nut in nut_list:
            if self._nen_nhuong_cho_con(doan, nut):
                # Cha CHIA PHẦN cho con: bản thân cha không điền gì, mỗi con tự nhận vai của
                # nó. Không đánh dấu `da_dung` cho dòng cha — con nằm sau nó vẫn phải quét được.
                self._gan_vai(
                    doan, nut.con, ket_qua,
                    da_dung=da_dung, da_co_vai=da_co_vai, da_co_khoa=da_co_khoa,
                )
                continue

            if nut.vai is None or nut.vai in da_co_vai or nut.para_index in da_dung:
                # Trùng vai: mẫu có hai mục cùng nghĩa ("Nội dung cuộc họp" và "Nội dung thảo
                # luận"). Điền cả hai cùng một nội dung là nhân đôi văn bản, nên chỉ giữ mục
                # ĐẦU TIÊN; mục sau để trống cho thư ký tự quyết.
                #
                # Không có vai nhưng CÓ khoá nhập tay -> vẫn phát ra, để màn HITL hiện ô
                # nhập. Không phát thì người dùng chẳng có đường nào điền mấy mục này.
                if (
                    nut.vai is None
                    and nut.khoa_nhap_tay
                    and nut.khoa_nhap_tay not in da_co_khoa
                    and nut.para_index not in da_dung
                ):
                    muc = self._dinh_vi(doan, nut, da_dung)
                    if muc is not None:
                        ket_qua.append(muc)
                        da_co_khoa.add(nut.khoa_nhap_tay)
                self._gan_vai(
                    doan, nut.con, ket_qua,
                    da_dung=da_dung, da_co_vai=da_co_vai, da_co_khoa=da_co_khoa,
                )
                continue

            muc = self._dinh_vi(doan, nut, da_dung)
            if muc is not None:
                ket_qua.append(muc)
                da_co_vai.add(nut.vai)

            self._gan_vai(
                doan, nut.con, ket_qua,
                da_dung=da_dung, da_co_vai=da_co_vai, da_co_khoa=da_co_khoa,
            )

    def _nen_nhuong_cho_con(self, doan: list[Paragraph], nut: NhanhMuc) -> bool:
        """Mục cha có nên nhường quyền điền cho nhánh con không?

        Hai điều kiện, phải đủ CẢ HAI:

        1. Trong nhánh con có mục khớp được vai. Nhường cho một nhánh toàn "không nhận ra" là
           tự bỏ trắng mục mà mình vốn điền được (mẫu "biên bản chung": `I. Thành phần tham
           dự:` có ba con `Chủ trì`/`Thư ký`/`Thành phần khác`, không con nào có vai).
        2. Bản thân cha KHÔNG có chỗ điền của riêng nó ngay bên dưới. Người soạn mẫu chừa hàng
           dấu chấm ngay dưới một nhãn tức là nhãn đó là chỗ điền thật, không phải cái hộp —
           lúc đó cha điền phần của mình, con nào trùng vai thì bị bỏ như mọi ca trùng vai
           khác. Thiếu điều kiện này thì `"Nội dung cuộc họp:" + hàng chấm + "Nội dung thảo
           luận:" + hàng chấm` bị hiểu thành cha-con và cha mất chỗ điền đang có sẵn.
        """
        return nut.co_vai_trong_nhanh_con() and not self._co_cho_dien_rieng(doan, nut)

    @staticmethod
    def _co_cho_dien_rieng(doan: list[Paragraph], nut: NhanhMuc) -> bool:
        """Chỗ điền nằm ngay sau dấu hai chấm, hoặc ở dòng không rỗng đầu tiên bên dưới."""
        if nut.phan_sau.strip():
            return True
        for j in range(nut.para_index + 1, min(nut.ket_thuc, len(doan))):
            tho = doan[j].text.strip()
            if not tho:
                continue
            return bool(_CHI_DAU_CHAM.match(tho))
        return False

    # ------------------------------------------------------------------ nội bộ

    @staticmethod
    def _pham_vi_ghi_sau_nhan(text: str) -> tuple[int, int]:
        """Đoạn `[start, end)` sẽ bị thay bằng giá trị, cho dòng dạng "Nhãn: chỗ điền".

        Neo vào HÀNG CHẤM chứ không lấy trọn phần sau dấu hai chấm. Bản cũ lấy trọn
        (`text.index(":") + 1` đến hết dòng) nên nuốt luôn tab/khoảng trắng ngăn cách, điền
        xong ra "Thời gian bắt đầu:09 giờ 30 phút" dính liền — nhìn cẩu thả trong một văn bản
        có hiệu lực pháp lý.

        Nhánh dự phòng (không có hàng chấm nào) bỏ qua khoảng trắng đầu vì đúng lý do đó.

        Neo vào hàng chấm cũng giữ được chữ nằm SAU chỗ điền, nhưng hiện chưa có đường nào dẫn
        tới đây với dạng ấy: `_tach_nhan` loại thẳng dòng còn chữ thật sau dấu hai chấm, để
        khỏi nhầm dòng đã điền sẵn là chỗ trống. Ghi ra đây để ai định nới `_tach_nhan` biết
        chỗ này đã sẵn sàng — đừng nới chỉ vì thấy nó thừa.
        """
        sau_hai_cham = text.index(":") + 1
        con_lai = text[sau_hai_cham:]

        cham = _HANG_CHAM.search(con_lai)
        if cham is not None:
            return sau_hai_cham + cham.start(), sau_hai_cham + cham.end()

        bo_qua = len(con_lai) - len(con_lai.lstrip(" 	"))
        return sau_hai_cham + bo_qua, len(text)

    @staticmethod
    def _lam_gon_nhan(nhan: str) -> str:
        """Bỏ đuôi dấu chấm khỏi nhãn hiển thị: "CÔNG TY …………" -> "CÔNG TY"."""
        return _CHAM_CUOI_DONG.sub("", nhan).strip() or nhan

    @staticmethod
    def _tach_nhan(text: str) -> tuple[str | None, str]:
        """`"II. Nội dung cuộc họp: ……"` -> `("II. Nội dung cuộc họp", " ……")`.

        Chỉ nhận dòng mà PHẦN SAU dấu hai chấm không có văn bản thật — có chữ ở đó nghĩa là
        dòng này đã được điền sẵn hoặc là câu văn, không phải chỗ trống cần điền.
        Dòng không có dấu hai chấm vẫn được nhận (heading kiểu "5. Các quyết định").
        """
        tho = text.strip()
        if not tho or _CHI_DAU_CHAM.match(tho):
            return None, ""

        if ":" in tho:
            nhan, sau = tho.split(":", 1)
            if not _CHI_DAU_CHAM.match(sau):
                return None, ""
            return nhan.strip(), sau

        return tho, ""

    @staticmethod
    def _cap_muc(nhan: str) -> int:
        """Cấp của mục, đọc từ kiểu đánh số. Không có cấu hình nào cả — chính cái `I.` / `1.`
        mà người soạn mẫu gõ ra đã nói rõ đây là mục lớn hay mục nhỏ.
        """
        if _SO_LA_MA.match(nhan):
            return CAP_LA_MA
        if _SO_A_RAP.match(nhan):
            return CAP_A_RAP
        return CAP_NHAN_TRAN

    @classmethod
    def _bo_so_muc(cls, nhan: str) -> str:
        return _SO_A_RAP.sub("", _SO_LA_MA.sub("", nhan)).strip()

    @classmethod
    def _khoa_nhap_tay(cls, nhan: str) -> str:
        """Nhãn -> tên trường NHẬP TAY, hoặc `""`. Chỉ tra tập đóng `_NHAN_NHAP_TAY`."""
        if len(nhan) > _DAI_NHAN_TOI_DA:
            return ""
        key = chuan_hoa_field_key(cls._bo_so_muc(nhan))
        return _NHAN_NHAP_TAY.get(key, "") if key else ""

    @classmethod
    def _vai_tu_nhan(cls, nhan: str) -> FieldRole | None:
        """Nhãn mục -> vai. Chỉ dùng alias TẤT ĐỊNH của `minutes_field_resolver`, không đoán mò
        — cùng lý do đã ghi ở `_VAI_THEO_KEY`: "tên gần giống thì chắc là nó" là cách nhanh
        nhất để một mục bị điền nhầm nội dung.
        """
        if len(nhan) > _DAI_NHAN_TOI_DA:
            return None
        key = chuan_hoa_field_key(cls._bo_so_muc(nhan))
        return vai_cua_field_key(key) if key else None

    def _dinh_vi(
        self, doan: list[Paragraph], nut: NhanhMuc, da_dung: set[int]
    ) -> MucNhanDien | None:
        """Chọn đúng paragraph để ghi giá trị, theo thứ tự ưu tiên đã đo trên mẫu thật.

        Ưu tiên hàng dấu chấm ở DÒNG DƯỚI trước phần sau dấu hai chấm: giá trị nhiều dòng
        (danh sách người dự chẳng hạn) nhét ngay sau `"Thành phần tham dự: "` sẽ dính dòng đầu
        vào nhãn, còn hàng chấm bên dưới vốn đã dành sẵn cả dòng cho nội dung.
        """
        i = nut.para_index
        vi_tri_duoi = self._tim_hang_cham_trong_pham_vi(doan, nut, da_dung)
        if vi_tri_duoi is not None:
            da_dung.update({i, vi_tri_duoi})
            return MucNhanDien(
                vai=nut.vai,
                nhan=nut.nhan,
                vi_tri=PlaceholderPosition(
                    para_index=vi_tri_duoi, start=0, end=len(doan[vi_tri_duoi].text)
                ),
                kieu=KIEU_DUOI,
                khoa=nut.khoa_nhap_tay,
            )

        text = doan[i].text
        if nut.phan_sau.strip():
            # "Ngày họp: ……" — thay đúng đoạn dấu chấm, giữ nguyên nhãn (kể cả in đậm).
            da_dung.add(i)
            bat_dau, ket_thuc = self._pham_vi_ghi_sau_nhan(text)
            return MucNhanDien(
                vai=nut.vai,
                nhan=nut.nhan,
                vi_tri=PlaceholderPosition(
                    para_index=i, start=bat_dau, end=ket_thuc
                ),
                kieu=KIEU_SAU_NHAN,
                khoa=nut.khoa_nhap_tay,
            )

        if ":" not in text:
            # "CÔNG TY …………………" / "Tại ……………" — nhãn và chỗ điền cùng dòng, KHÔNG có dấu
            # hai chấm ngăn cách. Rất hay gặp ở phần đầu biên bản; không xử lý thì mấy ô
            # này rơi hết vào 'bỏ qua' dù nhãn đã nhận ra được.
            duoi_cham = _CHAM_CUOI_DONG.search(text)
            if duoi_cham is not None:
                da_dung.add(i)
                return MucNhanDien(
                    vai=nut.vai,
                    nhan=self._lam_gon_nhan(nut.nhan),
                    vi_tri=PlaceholderPosition(
                        para_index=i, start=duoi_cham.start(), end=duoi_cham.end()
                    ),
                    kieu=KIEU_SAU_NHAN,
                    khoa=nut.khoa_nhap_tay,
                )
            # Heading trần không có dấu hai chấm cũng không có hàng chấm nào bên dưới: không có
            # chỗ nào để ghi mà không phá bố cục mẫu -> bỏ, để thư ký tự thêm.
            return None

        # "I. Thành phần tham dự:" mà bên dưới toàn nhãn con, không có hàng chấm nào -> nối
        # giá trị vào cuối chính dòng nhãn. Xấu hơn hai kiểu trên nhưng vẫn ĐÚNG chỗ, và người
        # dùng thấy được để kéo lại — hơn hẳn việc bỏ mục đi im lặng.
        da_dung.add(i)
        return MucNhanDien(
            vai=nut.vai,
            nhan=nut.nhan,
            vi_tri=PlaceholderPosition(para_index=i, start=len(text), end=len(text)),
            kieu=KIEU_NOI_TIEP,
            khoa=nut.khoa_nhap_tay,
        )

    def _tim_hang_cham_trong_pham_vi(
        self, doan: list[Paragraph], nut: NhanhMuc, da_dung: set[int]
    ) -> int | None:
        """Hàng dấu chấm đầu tiên NẰM TRONG phạm vi của mục này, hoặc `None`.

        Phạm vi (`nut.ket_thuc`) mới là thứ chặn đúng, không phải một khoảng cách cố định:
        hàng chấm nằm dưới một mục CON vẫn thuộc về mục cha (mẫu "biên bản chung":
        `I. Thành phần tham dự:` -> `3. Thành phần khác:` -> hàng chấm, cách 4 dòng), còn hàng
        chấm của mục KHÁC thì không bao giờ với tới được vì đã ra ngoài phạm vi.

        Bên trong phạm vi chắc chắn không có mục con nào khớp vai — nếu có thì `_gan_vai` đã
        cho mục cha nhường rồi, không chạy tới đây. Nên hàng chấm đầu tiên gặp được là của
        mục này.

        Bỏ qua paragraph RỖNG (chỉ là khoảng cách trình bày, Word đầy thứ đó) thay vì ghi vào:
        ghi vào dòng trắng làm nội dung trôi khỏi mục.
        """
        for j in range(nut.para_index + 1, min(nut.ket_thuc, len(doan))):
            if j in da_dung:
                continue
            tho = doan[j].text.strip()
            if not tho:
                continue
            if _CHI_DAU_CHAM.match(tho):
                return j
        return None


def _khoa_vi_tri(muc: MucNhanDien) -> tuple[int, int, int, int, int]:
    """Sắp kết quả theo thứ tự tài liệu — các bộ quét chạy rời nhau nên phải trộn lại.

    Thân bài trước, rồi tới từng bảng theo thứ tự xuất hiện: `table_index` là `None` ở thân
    bài nên quy về -1. Thiếu vế này thì mục ở ô bảng có `para_index=0` bị xếp lẫn lên đầu,
    trước cả những mục thật sự nằm đầu thân bài.
    """
    vt = muc.vi_tri
    return (
        -1 if vt.table_index is None else vt.table_index,
        vt.row or 0,
        vt.col or 0,
        vt.para_index or 0,
        vt.start or 0,
    )


def _khoa_para(nut: NhanhMuc) -> int:
    """Key sắp xếp tách riêng thành hàm (ràng buộc OOP của dự án: không dùng `lambda`)."""
    return nut.para_index
