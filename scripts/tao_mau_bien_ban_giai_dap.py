"""Sinh mẫu `.docx` BIÊN BẢN BUỔI GIẢI ĐÁP / HỌP TRAO ĐỔI — đúng thể thức hành chính VN.

Vì sao không dùng `MinutesTemplateBuilder.tao_mau_chuan()`: mẫu đó cắm sẵn `{{field_key}}`
(nhánh Jinja), tức bỏ qua hoàn toàn `PlaceholderScanner` + `TemplateFieldParser` + bản chuyển
Jinja. Mẫu ở đây cố ý viết bằng dấu `……` như mẫu Word người dùng tải trên mạng, để phép thử
đi ĐÚNG con đường mà người dùng thật sẽ đi.

Khác mẫu ĐHĐCĐ ở chỗ quan trọng nhất: KHÔNG có mục "biểu quyết"/"số phiếu". Buổi giải đáp
không biểu quyết gì cả; để sẵn ô đó trong mẫu là mời hệ thống điền bừa vào một mục mang hiệu
lực pháp lý (lỗi số 1 đo được ở lần chạy trước).

Nhãn từng mục được chọn để TRÙNG bí danh trong `minutes_field_resolver._VAI_THEO_KEY`
("Thành phần tham dự", "Nội dung thảo luận", "Việc cần làm", "Vấn đề tồn đọng"...), vì
`TemplateFieldParser` đặt tên biến dựa trên nhãn dòng ngay trước chỗ điền. Nhờ vậy phần lớn
trường về nhánh alias TẤT ĐỊNH thay vì nhánh `vai_goi_y` do LLM đoán.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

_CHO_DIEN = "…………………………………………"

# (số mục, nhãn hiển thị) — nhãn PHẢI khớp bí danh trong `_VAI_THEO_KEY`, xem docstring.
_MUC_NOI_DUNG: list[tuple[str, str]] = [
    ("1", "Mục đích cuộc họp"),
    ("2", "Nội dung thảo luận"),
    ("3", "Ý kiến phát biểu của từng thành viên"),
    ("4", "Các nội dung được ghi nhận"),
    ("5", "Các quyết định"),
    ("6", "Việc cần làm"),
    ("7", "Vấn đề tồn đọng"),
]


def _dong_nhan(document: Document, nhan: str, cho_dien: str = _CHO_DIEN) -> None:
    """Nhãn và chỗ điền CÙNG một dòng — chỉ dùng cho trường ĐƠN TRỊ (ngày, giờ, chủ trì)."""
    doan = document.add_paragraph()
    chay = doan.add_run(f"{nhan}: ")
    chay.bold = True
    doan.add_run(cho_dien)


def _khoi_danh_sach(document: Document, nhan: str) -> None:
    """Nhãn một dòng, chỗ điền ở dòng RIÊNG bên dưới — cho trường ĐA TRỊ.

    Vì sao tách dòng: giá trị đa trị là chuỗi nhiều dòng ("- A
- B"), `docxtpl.Listing` chèn
    `<w:br/>` NGAY TẠI vị trí biến. Đặt biến ngay sau "Nhãn: " thì phần tử đầu dính vào nhãn
    ("Thành phần tham dự: - SPEAKER_00") còn các phần tử sau mới xuống dòng — lệch hẳn so với
    cách một thư ký trình bày. Đây là ràng buộc của mẫu, không phải của exporter.
    """
    doan = document.add_paragraph()
    doan.add_run(f"{nhan}:").bold = True
    document.add_paragraph(_CHO_DIEN)


def tao_mau() -> bytes:
    document = Document()

    # --- Quốc hiệu, tiêu ngữ (thể thức bắt buộc của văn bản hành chính VN) ---
    bang = document.add_table(rows=2, cols=2)
    bang.cell(0, 0).text = "ĐƠN VỊ: …………………………"
    bang.cell(1, 0).text = "Số: …………/BB-……"
    o_phai_tren = bang.cell(0, 1).paragraphs[0]
    o_phai_tren.add_run("CỘNG HOÀ XÃ HỘI CHỦ NGHĨA VIỆT NAM").bold = True
    o_phai_tren.alignment = WD_ALIGN_PARAGRAPH.CENTER
    o_phai_duoi = bang.cell(1, 1).paragraphs[0]
    o_phai_duoi.add_run("Độc lập – Tự do – Hạnh phúc").bold = True
    o_phai_duoi.alignment = WD_ALIGN_PARAGRAPH.CENTER

    document.add_paragraph()

    tieu_de = document.add_heading("BIÊN BẢN BUỔI GIẢI ĐÁP THẮC MẮC", level=1)
    tieu_de.alignment = WD_ALIGN_PARAGRAPH.CENTER

    phu_de = document.add_paragraph()
    phu_de.alignment = WD_ALIGN_PARAGRAPH.CENTER
    phu_de.add_run("Tiêu đề cuộc họp: ").bold = True
    phu_de.add_run(_CHO_DIEN)

    # --- Thời gian, hình thức ---
    _dong_nhan(document, "Ngày họp")
    _dong_nhan(document, "Thời lượng")
    _dong_nhan(document, "Hình thức tổ chức")
    _dong_nhan(document, "Chủ trì")
    _dong_nhan(document, "Thư ký")

    # --- I. Thành phần ---
    document.add_heading("I. THÀNH PHẦN THAM DỰ", level=2)
    _khoi_danh_sach(document, "Thành phần tham dự")
    _khoi_danh_sach(document, "Thành viên vắng mặt")

    # --- II. Nội dung ---
    document.add_heading("II. NỘI DUNG", level=2)
    for so, nhan in _MUC_NOI_DUNG:
        muc = document.add_heading(f"{so}. {nhan}", level=3)
        for run in muc.runs:
            run.font.size = Pt(12)
        document.add_paragraph(_CHO_DIEN)

    # --- III. Kết thúc + chữ ký ---
    document.add_heading("III. KẾT THÚC", level=2)
    ket = document.add_paragraph(
        "Biên bản được lập xong hồi …………… cùng ngày, đã đọc lại cho những người có mặt "
        "cùng nghe và thống nhất thông qua."
    )
    ket.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    document.add_paragraph()
    chu_ky = document.add_table(rows=2, cols=2)
    chu_ky.cell(0, 0).paragraphs[0].add_run("THƯ KÝ").bold = True
    chu_ky.cell(0, 1).paragraphs[0].add_run("CHỦ TRÌ").bold = True
    for cot in (0, 1):
        chu_ky.cell(0, cot).paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        o = chu_ky.cell(1, cot).paragraphs[0]
        o.add_run("(Ký, ghi rõ họ tên)")
        o.alignment = WD_ALIGN_PARAGRAPH.CENTER

    from io import BytesIO

    out = BytesIO()
    document.save(out)
    return out.getvalue()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--ra", type=Path, required=True)
    a = p.parse_args()
    a.ra.parent.mkdir(parents=True, exist_ok=True)
    a.ra.write_bytes(tao_mau())
    print(f"Đã tạo mẫu: {a.ra}")


if __name__ == "__main__":
    main()
