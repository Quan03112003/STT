"""Sinh mẫu `.docx` biên bản cuộc họp theo **Mẫu 1.9 - Biên bản**, Phụ lục III Nghị định
30/2020/NĐ-CP — cắm sẵn đúng bộ từ khoá dành riêng của `MinutesFieldResolver` (xem
docs/planning/minutes_autofill_plan.md §2.1/§4).

Lý do tồn tại: bộ từ khoá dành riêng (`{{ds_quyet_dinh}}`, `{{ds_viec_can_lam}}`...) chỉ hữu
ích nếu người dùng biết chính xác tên biến. Bắt họ đọc tài liệu rồi tự gõ `{{...}}` vào Word là
ma sát không cần thiết — cho tải sẵn một file chạy được ngay rẻ hơn nhiều. Endpoint gọi hàm này
là `GET /contracts/templates/starter?document_type=minutes` (xem `endpoints/contracts.py`).

=== VÌ SAO PHẢI ĐÚNG THỂ THỨC NHÀ NƯỚC ===

Bản trước dựng bằng `Document()` mặc định của python-docx: Calibri 11pt, lề 25,4 mm bốn phía,
`add_heading` màu xanh. Biên bản in ra từ mẫu đó KHÔNG nộp được cho cơ quan nhà nước — sai
phông, sai cỡ, sai lề, thiếu Quốc hiệu/Tiêu ngữ, thiếu khối chữ ký, thiếu nơi nhận.

Toàn bộ hằng số thể thức nằm ở `nghi_dinh_30.py` kèm số hiệu điều khoản sinh ra chúng.

=== VÌ SAO DÙNG `{{bien}}` CHỨ KHÔNG PHẢI HÀNG DẤU CHẤM NHƯ MẪU GỐC ===

Mẫu 1.9 trong Phụ lục III để hàng `............` ở mỗi chỗ điền. Ở đây thay bằng `{{ten_bien}}`
vì `TemplateFieldParser.phan_tich` chọn nhánh xử lý theo hình dạng file, và hai nhánh loại trừ
nhau (`template_parser.py:185` — có biến Jinja thì trả luôn, không chạy `MinutesSectionScanner`):

    có `{{...}}`      -> nhánh Jinja  -> `MinutesFieldResolver` điền TẤT ĐỊNH, không gọi LLM
    chỉ có nhãn+chấm  -> nhánh quét mục -> phải đoán nhãn nào ứng với vai nào

Đo trên chính nhãn của Mẫu 1.9: "Chủ trì (chủ tọa):", "Thư ký (người ghi biên bản):", "Nội dung
(theo diễn biến cuộc họp/hội nghị/hội thảo):" đều KHÔNG khớp bộ từ khoá (`_NHAN_NHAP_TAY` chỉ
có `chu_tri`, `thu_ky` trần, không có biến thể trong ngoặc). Giữ nguyên hàng chấm nghĩa là
người dùng tải mẫu chuẩn về rồi upload lại thì hệ thống nhận ra được ít trường hơn hẳn.

Thay hàng chấm bằng biến KHÔNG phá thể thức: sau khi render, giá trị nằm đúng vị trí đó với
đúng định dạng đó. Nghị định quy định cách TRÌNH BÀY, không quy định file mẫu phải chứa ký tự
chấm.

=== BA Ô ĐỂ NGƯỜI DÙNG TỰ SỬA TRONG WORD, KHÔNG BIẾN HOÁ ===

Tên cơ quan chủ quản, tên cơ quan ban hành, số/ký hiệu và địa danh giữ nguyên hàng chấm như mẫu
gốc, CÓ CHỦ ĐÍCH: đó là thông tin cố định của tổ chức, không suy ra được từ bản ghi âm. Biến
hoá chúng nghĩa là mỗi lần xuất file lại nhờ LLM đoán tên cơ quan — kiểu bịa tệ nhất, vì sai
mà nhìn vẫn hợp lý. Người dùng sửa một lần trong Word rồi dùng lại mãi, đúng như phòng hành
chính vẫn làm với giấy tiêu đề.

Ngược lại `chu_tri`, `thu_ky`, `dia_diem` VẪN là biến: chúng thay đổi theo từng cuộc họp và có
thể suy ra từ nội dung. Resolver không có vai cho chúng nên rơi xuống `FieldMapper`; không tìm
được fact thì trả None kèm `needs_review`, và màn HITL hiện ô cho người dùng gõ tay — vẫn tốt
hơn hàng dấu chấm mà chỉ Word mới sửa được.
"""

from __future__ import annotations

from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Mm, Pt

from src.services.nghi_dinh_30 import (
    CO_CHU_KY,
    CO_DIA_DANH,
    CO_NOI_DUNG,
    CO_NOI_NHAN_DANH_SACH,
    CO_NOI_NHAN_NHAN,
    CO_QUOC_HIEU,
    CO_SO_KY_HIEU,
    CO_TEN_CO_QUAN,
    CO_TEN_LOAI,
    CO_TIEU_NGU,
    QUOC_HIEU,
    TIEU_NGU,
    dat_bang_khong_ke,
    dat_kho_giay,
    dat_phong_chu_mac_dinh,
    dat_so_trang,
    dinh_dang_noi_dung,
    tat_gian_chu_khi_ngat_dong,
    them_dong,
    them_ke_ngang,
)

_TEN_LOAI = "BIÊN BẢN"

# Chiều rộng vùng chữ = 210 - 30 (lề trái) - 15 (lề phải) = 165 mm.
#
# Tỉ lệ 60/105 lấy theo đúng Mẫu 1.9 gốc (đo được 61,5/105,2 mm trên khổ Letter lề 1 inch).
# Cột trái hẹp hơn vì tên cơ quan xuống dòng được, còn Quốc hiệu là một dòng KHÔNG được ngắt.
_RONG_VUNG_CHU = Mm(165)
# Ràng buộc thật nằm ở CỘT PHẢI: Quốc hiệu đo được 92,6 mm ở cỡ 13 đậm và KHÔNG được ngắt
# dòng, nên cột phải phải rộng hơn thế một khoảng an toàn -> 101 mm. Cột trái nhận phần còn
# lại (64 mm), vẫn dư cho "TÊN CƠ QUAN, TỔ CHỨC" (~52 mm).
#
# Mẫu 1.9 gốc chia 61,5/105,2 mm, nhưng đó là đo trên khổ Letter lề 1 inch — bề rộng vùng chữ
# khác, không bê thẳng sang được.
_RONG_O_TRAI = Mm(64)
_RONG_O_PHAI = Mm(101)

# Ba đường kẻ, ba tỉ lệ khác nhau vì §1b và §2b/§5b yêu cầu khác nhau, và vì mỗi đường nằm
# trong một vùng rộng khác nhau. Tất cả đo trên bản render PDF thật (Word, khổ A4):
#
#   §2b tên cơ quan  "1/3 đến 1/2 độ dài dòng chữ" — dòng chữ ~55 mm trong ô 64 mm
#                    -> 0,40 x 64 = 26 mm = 47% dòng chữ
#   §1b Tiêu ngữ     "bằng độ dài của dòng chữ"    — dòng chữ ~60 mm trong ô 101 mm
#                    -> 0,59 x 101 = 60 mm = 100% dòng chữ
#   §5b trích yếu    "1/3 đến 1/2 độ dài dòng chữ" — trích yếu dài ~109 mm trong vùng 165 mm
#                    -> 0,33 x 165 = 54 mm = 50% dòng chữ
#
# Trích yếu là dòng DUY NHẤT không đoán trước được độ dài (tên cuộc họp do người dùng đặt). 0,33
# chọn theo tên cuộc họp dài trung bình; tên rất ngắn thì đường kẻ nhỉnh hơn 1/2 một chút.
_TY_LE_KE_TEN_CO_QUAN = 0.40
_TY_LE_KE_TIEU_NGU = 0.59
_TY_LE_KE_TRICH_YEU = 0.33

# (số thứ tự + tiêu đề khoản, tên biến). Tên biến PHẢI khớp đúng một khoá trong
# `minutes_field_resolver._VAI_THEO_KEY`, nếu không mẫu sẽ rơi xuống FieldMapper (LLM) thay vì
# được điền tất định. Test `test_minutes_template_builder.py::test_moi_bien_deu_co_vai_tat_dinh`
# canh giữ ràng buộc này.
#
# Chia mục con dưới "Nội dung" là hợp quy: §6c cho phép nội dung "được phân chia thành các
# phần, mục từ lớn đến nhỏ theo một trình tự nhất định", và §6đ quy định sẵn cách trình bày
# khoản có tiêu đề — số Ả Rập, in thường, đậm, cùng cỡ chữ với lời văn.
_MUC_NOI_DUNG = [
    ("Mục đích, chương trình cuộc họp", "muc_dich"),
    ("Các vấn đề được thảo luận", "noi_dung_thao_luan"),
    ("Ý kiến phát biểu của các thành viên dự họp", "y_kien_phat_bieu"),
    ("Các quyết định đã được thông qua", "ds_quyet_dinh"),
    ("Phân công công việc", "ds_viec_can_lam"),
    ("Vấn đề còn tồn đọng", "ds_van_de_ton_dong"),
    ("Kết luận cuộc họp", "ket_luan"),
]



class MinutesTemplateBuilder:
    """Không giữ state — tạo mới mỗi lần dùng, giống quy ước `DocumentExporter`."""

    def __init__(self) -> None:
        pass

    def tao_mau_chuan(self) -> bytes:
        document = Document()
        dat_kho_giay(document)
        dat_phong_chu_mac_dinh(document)
        dat_so_trang(document)
        tat_gian_chu_khi_ngat_dong(document)

        self._them_khoi_dau_trang(document)
        self._them_ten_loai_va_trich_yeu(document)
        self._them_phan_mo_dau(document)
        self._them_phan_noi_dung(document)
        self._them_dong_ket_thuc(document)
        self._them_khoi_chu_ky(document)
        self._them_noi_nhan(document)

        out = BytesIO()
        document.save(out)
        return out.getvalue()

    # ---------------------------------------------------------------- phần đầu

    def _them_khoi_dau_trang(self, document: Document) -> None:
        """Ô 1-4 Mục IV: tên cơ quan bên trái, Quốc hiệu/Tiêu ngữ bên phải, cùng một hàng.

        Dùng bảng 2 cột không kẻ chứ không dùng tab: tên cơ quan dài thì phải tự xuống dòng
        trong cột của nó mà không đẩy Quốc hiệu đi đâu cả — tab không làm được việc đó.
        """
        bang = document.add_table(rows=1, cols=2)
        dat_bang_khong_ke(bang, _RONG_O_TRAI, _RONG_O_PHAI)
        trai, phai = bang.rows[0].cells

        # --- Ô 2: tên cơ quan, tổ chức ban hành (§2b) ---
        # Chữ dùng đúng như Mẫu 1.9 gốc ("TÊN CQ, TC CHỦ QUẢN" chứ không viết đủ).
        them_dong(
            trai,
            "TÊN CQ, TC CHỦ QUẢN",
            co_chu=CO_TEN_CO_QUAN,
            in_hoa=True,
            dung_doan_dau=True,
        )
        them_dong(
            trai, "TÊN CƠ QUAN, TỔ CHỨC", co_chu=CO_TEN_CO_QUAN, dam=True, in_hoa=True
        )
        them_ke_ngang(trai, rong_o=_RONG_O_TRAI, ty_le=_TY_LE_KE_TEN_CO_QUAN)

        # --- Ô 3: số, ký hiệu (§3c). "Số" in thường, ký hiệu in hoa, cùng cỡ 13 ---
        them_dong(trai, "", co_chu=CO_SO_KY_HIEU)
        them_dong(trai, "Số:.../BB-......", co_chu=CO_SO_KY_HIEU)

        # --- Ô 1: Quốc hiệu và Tiêu ngữ (§1) ---
        them_dong(
            phai, QUOC_HIEU, co_chu=CO_QUOC_HIEU, dam=True, in_hoa=True, dung_doan_dau=True
        )
        them_dong(phai, TIEU_NGU, co_chu=CO_TIEU_NGU, dam=True)
        # §1b: đường kẻ "có độ dài bằng độ dài của dòng chữ". Tiêu ngữ ngắn hơn bề rộng ô nên
        # co về ~4/5, nếu không đường kẻ dài hơn hẳn dòng chữ nó gạch dưới.
        them_ke_ngang(phai, rong_o=_RONG_O_PHAI, ty_le=_TY_LE_KE_TIEU_NGU)

        # --- Ô 4: địa danh và thời gian ban hành (§4c) — in thường, NGHIÊNG ---
        them_dong(phai, "", co_chu=CO_DIA_DANH)
        them_dong(
            phai,
            "..........., ngày      tháng      năm  ......",
            co_chu=CO_DIA_DANH,
            nghieng=True,
        )

    def _them_ten_loai_va_trich_yeu(self, document: Document) -> None:
        """Ô 5a: tên loại in hoa đậm, trích yếu ngay dưới in thường đậm, kẻ ngang dưới (§5b)."""
        document.add_paragraph()

        them_dong(
            document, _TEN_LOAI, co_chu=CO_TEN_LOAI, dam=True, in_hoa=True
        ).paragraph_format.space_before = Pt(12)

        them_dong(document, "{{ tieu_de_cuoc_hop }}", co_chu=CO_TEN_LOAI, dam=True)
        # Vùng chữ rộng 165 mm; kẻ 1/3-1/2 như §5b.
        them_ke_ngang(document, rong_o=_RONG_VUNG_CHU, ty_le=_TY_LE_KE_TRICH_YEU)

        document.add_paragraph()

    # ---------------------------------------------------------------- nội dung

    def _them_phan_mo_dau(self, document: Document) -> None:
        """Bốn dòng mở đầu của Mẫu 1.9, giữ nguyên thứ tự và cách diễn đạt của mẫu gốc."""
        self._them_dong_nhan(
            document,
            "Thời gian bắt đầu: ",
            "{{ gio }} giờ {{ phut }} phút, ngày {{ ngay }} tháng {{ thang }} năm {{ nam }}",
        )
        self._them_dong_nhan(document, "Địa điểm: ", "{{ dia_diem }}")
        self._them_muc_xuong_dong(
            document, "Thành phần tham dự:", "{{ ds_nguoi_tham_du }}"
        )
        self._them_dong_nhan(document, "Chủ trì (chủ tọa): ", "{{ chu_tri }}")
        self._them_dong_nhan(document, "Thư ký (người ghi biên bản): ", "{{ thu_ky }}")

    def _them_phan_noi_dung(self, document: Document) -> None:
        """Nhãn "Nội dung" rồi các khoản có tiêu đề (§6đ)."""
        nhan = dinh_dang_noi_dung(document.add_paragraph(), thut_dau_dong=False)
        nhan.add_run(
            "Nội dung (theo diễn biến cuộc họp/hội nghị/hội thảo):"
        ).font.size = CO_NOI_DUNG

        for so_thu_tu, (tieu_de, ten_bien) in enumerate(_MUC_NOI_DUNG, start=1):
            # §6đ: "Nếu khoản có tiêu đề, số thứ tự và tiêu đề của khoản được trình bày trên
            # một dòng riêng, bằng chữ in thường, cỡ chữ bằng cỡ chữ của phần lời văn, kiểu
            # chữ đứng, đậm."
            doan_tieu_de = dinh_dang_noi_dung(document.add_paragraph())
            chay_tieu_de = doan_tieu_de.add_run(f"{so_thu_tu}. {tieu_de}")
            chay_tieu_de.font.size = CO_NOI_DUNG
            chay_tieu_de.font.bold = True

            doan_gia_tri = dinh_dang_noi_dung(
                document.add_paragraph(), thut_ca_khoi=True
            )
            doan_gia_tri.add_run(f"{{{{ {ten_bien} }}}}").font.size = CO_NOI_DUNG

    def _them_dong_ket_thuc(self, document: Document) -> None:
        """Dòng kết của Mẫu 1.9. Giờ kết thúc để trống: hệ thống không có vai nào cho nó, và
        đoán bằng LLM thì ra một con số nhìn hợp lý mà không dựa trên gì cả."""
        doan = dinh_dang_noi_dung(document.add_paragraph())
        doan.add_run(
            "Cuộc họp (hội nghị, hội thảo) kết thúc vào ...... giờ ......, "
            "ngày ...... tháng ...... năm ....../."
        ).font.size = CO_NOI_DUNG

    def _them_muc_xuong_dong(
        self, document: Document, nhan: str, gia_tri: str
    ) -> None:
        """Nhãn đứng riêng một dòng, giá trị bắt đầu từ dòng dưới.

        Dùng cho trường DANH SÁCH. Viết nối tiếp kiểu "Thành phần tham dự: - Nguyễn Văn A" thì
        người đầu tiên bị kéo lên nằm cạnh nhãn còn những người sau xuống dòng — nhìn như người
        đó thuộc về cái nhãn chứ không phải là một mục ngang hàng với các mục còn lại.

        Giá trị thụt cả khối 1 cm, cùng mức với giá trị của các mục đánh số trong phần Nội dung,
        để mắt đọc thấy đây là một khối chứ không phải lời văn chạy tiếp.
        """
        nhan_doan = dinh_dang_noi_dung(document.add_paragraph(), thut_dau_dong=False)
        nhan_doan.add_run(nhan).font.size = CO_NOI_DUNG
        # Nhãn và danh sách là MỘT mục, không phải hai đoạn rời — bỏ khoảng cách 6pt giữa chúng
        # để danh sách bám ngay dưới nhãn.
        nhan_doan.paragraph_format.space_after = Pt(0)

        gia_tri_doan = dinh_dang_noi_dung(document.add_paragraph(), thut_ca_khoi=True)
        gia_tri_doan.add_run(gia_tri).font.size = CO_NOI_DUNG

    def _them_dong_nhan(self, document: Document, nhan: str, gia_tri: str) -> None:
        """Một dòng "Nhãn: giá trị" của phần mở đầu.

        Nhãn KHÔNG đậm: đo trên Mẫu 1.9 gốc, cả năm dòng mở đầu ("Thời gian bắt đầu",
        "Địa điểm"...) đều là chữ đứng thường. Bôi đậm cho dễ nhìn nghe hợp lý nhưng làm mẫu
        lệch bản chuẩn — chỗ duy nhất §6đ cho phép đậm là tiêu đề của khoản, tức các mục đánh
        số trong phần Nội dung.
        """
        doan = dinh_dang_noi_dung(document.add_paragraph(), thut_dau_dong=False)
        doan.add_run(nhan).font.size = CO_NOI_DUNG
        doan.add_run(gia_tri).font.size = CO_NOI_DUNG

    # ---------------------------------------------------------------- phần cuối

    def _them_khoi_chu_ky(self, document: Document) -> None:
        """Ô 7: THƯ KÝ bên trái, CHỦ TỌA bên phải — đúng Mẫu 1.9.

        Biên bản khác các loại văn bản khác ở chỗ có HAI chữ ký. Chức danh in hoa đậm, chừa ba
        dòng trống cho chữ ký tay, họ tên in thường đậm canh giữa dưới chức danh (§7đ).
        """
        document.add_paragraph()
        bang = document.add_table(rows=1, cols=2)
        dat_bang_khong_ke(bang, Mm(75), Mm(90))
        trai, phai = bang.rows[0].cells

        them_dong(trai, "THƯ KÝ", co_chu=CO_CHU_KY, dam=True, in_hoa=True, dung_doan_dau=True)
        them_dong(
            phai, "CHỦ TỌA", co_chu=CO_CHU_KY, dam=True, in_hoa=True, dung_doan_dau=True
        )

        # Chỗ trống cho chữ ký tay hoặc ảnh chữ ký số (§7d: ảnh .png nền trong suốt, đặt giữa
        # chức vụ và họ tên).
        for _ in range(3):
            them_dong(trai, "", co_chu=CO_CHU_KY)
            them_dong(phai, "", co_chu=CO_CHU_KY)

        # Mẫu gốc để nhãn "Họ và tên"; ở đây thay bằng biến vì hệ thống điền được tên thật.
        # Giữ nhãn thì mỗi biên bản xuất ra đều có chữ "Họ và tên" nằm chỗ đáng lẽ là tên người.
        them_dong(trai, "{{ thu_ky }}", co_chu=CO_CHU_KY, dam=True)
        them_dong(phai, "{{ chu_tri }}", co_chu=CO_CHU_KY, dam=True)

    def _them_noi_nhan(self, document: Document) -> None:
        """Ô 9b (§9d): "Nơi nhận" cỡ 12 nghiêng đậm, danh sách cỡ 11 đứng, sát lề trái.

        Đây là chỗ DUY NHẤT trong văn bản dùng cỡ chữ nhỏ hơn 13 — hai con số 12 và 11 là cố
        định, không phải khoảng như phần lớn quy định khác.
        """
        document.add_paragraph()
        them_dong(
            document,
            "Nơi nhận:",
            co_chu=CO_NOI_NHAN_NHAN,
            dam=True,
            nghieng=True,
            canh=WD_ALIGN_PARAGRAPH.LEFT,
        )
        for dong in ("- ..............;", "- Lưu: VT, Hồ sơ."):
            them_dong(
                document,
                dong,
                co_chu=CO_NOI_NHAN_DANH_SACH,
                canh=WD_ALIGN_PARAGRAPH.LEFT,
            )
