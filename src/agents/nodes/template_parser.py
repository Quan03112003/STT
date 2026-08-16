"""Template Field Parser — nhận diện biến trong mẫu hợp đồng/biên bản `.docx`.

Xem docs/planning/contract_autofill_plan.md §0/§5.2. PHẠM VI V1 (đã chốt, không tự ý mở
rộng): CHỈ nhận cú pháp Jinja2 `{{ten_bien}}` mà `docxtpl` hỗ trợ sẵn — `get_undeclared_
template_variables()` liệt kê CHÍNH XÁC 100% biến thật trong file, không phải suy đoán.
Nhận diện placeholder tự do (`[TÊN]`, ô bảng trống, `……`) là bài toán riêng, khó (xem
docs/architecture/detail/18-phan-bien-luong-sinh-hop-dong.md §4.4) — để V2.

LLM CHỈ làm việc PHỤ: đặt nhãn tiếng Việt dễ đọc + đoán field_type cho biến đã có sẵn tên thô
(vd `ten_ben_a` -> "Tên bên A"). Sai ở bước này chỉ làm nhãn hiển thị xấu, KHÔNG làm sai cấu
trúc dữ liệu — đó là lý do tách hẳn hai bước, không để LLM tự "phát hiện" biến.
"""

from __future__ import annotations

from io import BytesIO
from typing import Literal

from pydantic import BaseModel, Field

from src.core.logging import get_logger
from src.services.llm import ainvoke_ket_qua, get_structured_llm
from src.services.minutes_field_resolver import la_truong_danh_sach

logger = get_logger(__name__)

_NHAN_PROMPT = """Bạn đặt nhãn tiếng Việt dễ đọc + đoán kiểu dữ liệu cho các biến trích từ
một mẫu hợp đồng/biên bản .docx (tên biến do người soạn mẫu tự đặt, dạng {{{{ten_bien}}}}).

Yêu cầu MỖI biến trong danh sách dưới đây, không bỏ sót, không thêm biến khác:
- `field_key`: chép NGUYÊN VĂN tên biến đã cho — TUYỆT ĐỐI không đổi, không dịch, không sửa.
- `label`: nhãn tiếng Việt ngắn gọn, dễ hiểu cho người không rành kỹ thuật xem (vd
  "ten_ben_a" -> "Tên bên A", "ngay_ky" -> "Ngày ký", "so_tien_dong" -> "Số tiền (đồng)").
- `field_type`: một trong "text" | "date" | "currency" | "number" — đoán theo Ý NGHĨA tên
  biến (có "ngay"/"han"/"date" -> date; có "tien"/"gia"/"phi"/"luong" -> currency; có
  "so_luong"/"so_nam"/"phan_tram" thuần số không phải tiền -> number; còn lại -> text).

Danh sách biến (tên thô, cách nhau bởi dấu phẩy):
{ten_bien}
"""


class TruongDuDoan(BaseModel):
    field_key: str = Field(description="Chép nguyên văn tên biến gốc, không đổi")
    label: str = Field(description="Nhãn tiếng Việt ngắn gọn, dễ đọc")
    field_type: Literal["text", "date", "currency", "number"] = Field(
        description="Kiểu dữ liệu đoán theo ý nghĩa tên biến"
    )


class DanhSachTruongDuDoan(BaseModel):
    fields: list[TruongDuDoan]


class ParsedField:
    """Kết quả 1 biến đã parse — value object trả cho `ContractTemplateService` ghi DB."""

    __slots__ = ("field_key", "label", "field_type", "order_index")

    def __init__(
        self, *, field_key: str, label: str, field_type: str, order_index: int
    ) -> None:
        self.field_key = field_key
        self.label = label
        self.field_type = field_type
        self.order_index = order_index


class TemplateFieldParser:
    """Liệt kê biến Jinja2 trong mẫu `.docx` + nhờ LLM đặt nhãn dễ đọc.

    Không giữ state giữa các lần gọi — tạo mới mỗi lần dùng, giống quy ước
    `FactReviewService`/`VoiceprintMatcher`.
    """

    def __init__(self) -> None:
        pass

    async def phan_tich(self, docx_bytes: bytes) -> list[ParsedField]:
        """Điểm vào chính — gọi từ `parse_template_job` (RQ).

        Trả `[]` nếu mẫu không có biến Jinja2 nào (không phải lỗi — mẫu có thể chỉ là văn
        bản tĩnh, người dùng chưa thêm placeholder). Ném lỗi nếu file không mở được như
        `.docx` hợp lệ — đó MỚI là lỗi thật, `ContractTemplateService` bắt và đặt
        `status=failed`.
        """
        bien_tho = self._lay_bien_jinja(docx_bytes)
        if not bien_tho:
            return []
        return await self._doan_nhan_va_kieu(bien_tho)

    def _lay_bien_jinja(self, docx_bytes: bytes) -> set[str]:
        """Liệt kê CHÍNH XÁC biến `{{...}}` thật trong file — API thật của docxtpl, không
        phải suy đoán bằng LLM/regex."""
        from docxtpl import DocxTemplate

        template = DocxTemplate(BytesIO(docx_bytes))
        return template.get_undeclared_template_variables()

    async def _doan_nhan_va_kieu(self, bien_tho: set[str]) -> list[ParsedField]:
        """1 lệnh gọi LLM batch TOÀN BỘ biến, không phải 1 lệnh/biến — rẻ và nhanh hơn hẳn."""
        danh_sach_thu_tu = sorted(bien_tho)
        try:
            llm = get_structured_llm(DanhSachTruongDuDoan, temperature=0.0)
            prompt = _NHAN_PROMPT.format(ten_bien=", ".join(danh_sach_thu_tu))
            ket_qua: DanhSachTruongDuDoan = await ainvoke_ket_qua(
                llm, prompt, ten="TemplateFieldParser"
            )
        except Exception as exc:
            logger.warning(
                "TemplateFieldParser: LLM đặt nhãn thất bại (%s) — dùng field_key thô làm nhãn",
                exc,
            )
            return self._ket_qua_du_phong(danh_sach_thu_tu)

        return self._doi_chieu_voi_bien_that(danh_sach_thu_tu, ket_qua.fields)

    def _doi_chieu_voi_bien_that(
        self, danh_sach_thu_tu: list[str], du_doan: list[TruongDuDoan]
    ) -> list[ParsedField]:
        """Chỉ tin field_key nào THẬT SỰ có trong mẫu — bỏ biến LLM tự bịa thêm, và bù nhãn
        thô cho biến LLM bỏ sót (KHÔNG được mất 1 biến thật nào, dù LLM có làm tốt hay không).
        """
        nhan_theo_key = {
            d.field_key: d for d in du_doan if d.field_key in danh_sach_thu_tu
        }
        return [
            ParsedField(
                field_key=key,
                label=nhan_theo_key[key].label if key in nhan_theo_key else key,
                field_type=self._quyet_dinh_field_type(key, nhan_theo_key.get(key)),
                order_index=i,
            )
            for i, key in enumerate(danh_sach_thu_tu)
        ]

    def _quyet_dinh_field_type(
        self, field_key: str, du_doan: TruongDuDoan | None
    ) -> str:
        """`list` là TẤT ĐỊNH khi `field_key` khớp bộ từ khoá dành riêng của biên bản (xem
        `minutes_field_resolver`) — ĐÈ LÊN dự đoán của LLM, không hỏi ý kiến nó. LLM không
        biết `MinutesFieldResolver` sẽ nối nhiều dòng vào giá trị này, nên không có cơ sở nào
        để đoán đúng bằng luật tất định ở đây."""
        if la_truong_danh_sach(field_key):
            return "list"
        return du_doan.field_type if du_doan is not None else "text"

    def _ket_qua_du_phong(self, danh_sach_thu_tu: list[str]) -> list[ParsedField]:
        """LLM lỗi hoàn toàn — vẫn trả đủ field (nhãn = field_key thô) thay vì để trống,
        cùng triết lý `_thu_noi_van_giong`: lỗi kỹ thuật KHÔNG được chặn phần việc còn lại.
        `field_type` vẫn áp luật tất định `list` — không phụ thuộc LLM có chạy được hay không.
        """
        return [
            ParsedField(
                field_key=key,
                label=key,
                field_type="list" if la_truong_danh_sach(key) else "text",
                order_index=i,
            )
            for i, key in enumerate(danh_sach_thu_tu)
        ]
