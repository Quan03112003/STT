"""Sinh mẫu `.docx` biên bản cuộc họp CHUẨN — cắm sẵn đúng bộ từ khoá dành riêng của
`MinutesFieldResolver` (xem docs/planning/minutes_autofill_plan.md §2.1/§4).

Lý do tồn tại: bộ từ khoá dành riêng (`{{ds_quyet_dinh}}`, `{{ds_viec_can_lam}}`...) chỉ hữu
ích nếu người dùng biết chính xác tên biến. Bắt họ đọc tài liệu rồi tự gõ `{{...}}` vào Word là
ma sát không cần thiết — cho tải sẵn một file chạy được ngay rẻ hơn nhiều. Endpoint gọi hàm này
là `GET /contracts/templates/starter?document_type=minutes` (xem `endpoints/contracts.py`).
"""

from __future__ import annotations

from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

_TIEU_DE_CHINH = "BIÊN BẢN CUỘC HỌP"

# (nhãn hiển thị, field_key) — field_key PHẢI khớp đúng một khoá trong
# `minutes_field_resolver._VAI_THEO_KEY`, nếu không mẫu sẽ rơi xuống FieldMapper (LLM) thay vì
# được điền tất định. Test `test_minutes_field_resolver.py::test_starter_template_field_keys...`
# canh giữ ràng buộc này.
_MUC_METADATA = [
    ("Tiêu đề cuộc họp", "tieu_de_cuoc_hop"),
    ("Ngày họp", "ngay_hop"),
    ("Thời lượng", "thoi_luong"),
]

_MUC_NOI_DUNG = [
    ("Thành phần tham dự", "ds_nguoi_tham_du"),
    ("Nội dung thảo luận", "noi_dung_thao_luan"),
    ("Các quyết định", "ds_quyet_dinh"),
    ("Việc cần làm", "ds_viec_can_lam"),
    ("Vấn đề tồn đọng", "ds_van_de_ton_dong"),
]


class MinutesTemplateBuilder:
    """Không giữ state — tạo mới mỗi lần dùng, giống quy ước `DocumentExporter`."""

    def __init__(self) -> None:
        pass

    def tao_mau_chuan(self) -> bytes:
        document = Document()

        tieu_de = document.add_heading(_TIEU_DE_CHINH, level=1)
        tieu_de.alignment = WD_ALIGN_PARAGRAPH.CENTER

        for nhan, field_key in _MUC_METADATA:
            self._them_dong_metadata(document, nhan, field_key)

        document.add_paragraph()

        for nhan, field_key in _MUC_NOI_DUNG:
            self._them_muc_noi_dung(document, nhan, field_key)

        out = BytesIO()
        document.save(out)
        return out.getvalue()

    def _them_dong_metadata(self, document: Document, nhan: str, field_key: str) -> None:
        doan = document.add_paragraph()
        chay_nhan = doan.add_run(f"{nhan}: ")
        chay_nhan.bold = True
        doan.add_run(f"{{{{ {field_key} }}}}")

    def _them_muc_noi_dung(self, document: Document, nhan: str, field_key: str) -> None:
        tieu_de_muc = document.add_heading(nhan, level=2)
        for run in tieu_de_muc.runs:
            run.font.size = Pt(13)
        document.add_paragraph(f"{{{{ {field_key} }}}}")
