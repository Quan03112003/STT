"""Xuất file hợp đồng/biên bản đã điền — `.docx` bằng `docxtpl`. Xem
docs/planning/contract_autofill_plan.md §5.4. V1 (đã chốt, xem plan §0): CHỈ `.docx` — PDF
cần LibreOffice trong Docker image Render, để V2.

=== TRƯỜNG `list` (biên bản) — xem docs/planning/minutes_autofill_plan.md §2.2 ===

`filled_document_fields.value` là MỘT cột `Text`, nên giá trị của trường `list` (vd
`ds_quyet_dinh`) luôn là một chuỗi đã ghép sẵn nhiều dòng (`"- việc 1\\n- việc 2"`), không
phải cấu trúc `list[dict]`. Kế hoạch ban đầu có nhắc tới việc hỗ trợ CẢ mẫu dùng vòng lặp Jinja2
`{% for v in ds_viec %}{{ v.ten }}{% endfor %}` — không khả thi với schema hiện tại (không có
chỗ nào lưu lại `v.ten`/`v.han` tách rời sau khi đã ghép thành 1 chuỗi hiển thị), nên bị bỏ ở
bước triển khai này. CHỈ hỗ trợ mẫu viết `{{ ds_quyet_dinh }}` (một biến, không vòng lặp) — nếu
cần lại kiểu có cấu trúc, phải đổi `value` sang cột JSON, việc lớn hơn nhiều, để dành khi có
nhu cầu thật.

Không dùng chuỗi Python thường cho các trường này: `docxtpl`/Jinja2 nuốt mất `\\n` khi render
thẳng (Word cần `<w:br/>`, không phải ký tự xuống dòng thô) — phải bọc `docxtpl.Listing`, xem
`_boc_gia_tri`.
"""

from __future__ import annotations

from io import BytesIO

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor
from docxtpl import DocxTemplate, Listing

from src.db.enums import TemplateFieldType

_DRAFT_TEXT = "BẢN NHÁP — DRAFT"
_DRAFT_COLOR = RGBColor(0xC0, 0x00, 0x00)


class DocumentExporter:
    """Không giữ state giữa các lần gọi — tạo mới mỗi lần dùng."""

    def __init__(self) -> None:
        pass

    def xuat_docx(
        self,
        template_bytes: bytes,
        gia_tri: dict[str, str],
        *,
        field_types: dict[str, str] | None = None,
        la_ban_nhap: bool,
    ) -> bytes:
        """Render mẫu Jinja2 với `gia_tri` (field_key -> giá trị người dùng đã xác nhận).

        `field_types` (field_key -> `TemplateFieldType`, tuỳ chọn) — trường nào có kiểu `list`
        được bọc `Listing` để xuống dòng đúng trong Word; bỏ qua tham số này (mặc định `None`)
        thì hành vi giống hệt bản cũ (mọi trường là chuỗi thường) — dùng cho mẫu hợp đồng vốn
        không có trường `list`.
        `la_ban_nhap=True` -> chèn dòng "BẢN NHÁP — DRAFT" ở đầu văn bản. Gọi khi CÒN BẤT KỲ
        trường nào từng `needs_review=True` lúc xuất — xem `ContractFillService.xuat_ban`.
        `gia_tri[key]` rỗng ("") thay vì thiếu hẳn key cho trường chưa điền — `docxtpl`/Jinja2
        báo lỗi nếu thiếu biến, không được để KeyError làm hỏng cả lần xuất.
        """
        template = DocxTemplate(BytesIO(template_bytes))
        template.render(self._boc_gia_tri(gia_tri, field_types or {}))

        if la_ban_nhap:
            self._chen_watermark(template)

        out = BytesIO()
        template.save(out)
        return out.getvalue()

    def _boc_gia_tri(
        self, gia_tri: dict[str, str], field_types: dict[str, str]
    ) -> dict[str, str | Listing]:
        """Bọc `Listing` cho trường `list`, giữ nguyên chuỗi cho mọi trường khác."""
        ket_qua: dict[str, str | Listing] = {}
        for key, value in gia_tri.items():
            if field_types.get(key) == TemplateFieldType.LIST.value:
                ket_qua[key] = Listing(value)
            else:
                ket_qua[key] = value
        return ket_qua

    def _chen_watermark(self, template: DocxTemplate) -> None:
        document = template.docx
        if document.paragraphs:
            doan = document.paragraphs[0].insert_paragraph_before(_DRAFT_TEXT)
        else:
            doan = document.add_paragraph(_DRAFT_TEXT)

        doan.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for run in doan.runs:
            run.bold = True
            run.font.size = Pt(14)
            run.font.color.rgb = _DRAFT_COLOR
