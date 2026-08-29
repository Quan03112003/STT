"""Hợp đồng sản xuất của TemplateParser — hàng nào Qwen trả về là DÙNG ĐƯỢC.

Đây là NƠI DUY NHẤT quyết định "hàng này hợp lệ hay không". Nó tồn tại vì một lý do rất
hẹp: chọn ra những hàng cần đường cứu DeepSeek. Qwen V5 là model chính; DeepSeek là lối
thoát hiểm cho hàng Qwen KHÔNG dùng được, không phải trọng tài chấm điểm giữa hai model.

VÌ SAO KHÔNG COI "khoá ngoài 35 canonical key" LÀ KHÔNG HỢP LỆ
--------------------------------------------------------------
System prompt lúc train (chép trong `src/modal/templateparser_v5.py`) nói thẳng:

    "nếu là field hợp lệ nhưng thật sự ngoài taxonomy, KHÔNG ép vào field gần nhất;
     hãy tự sinh field_key tiếng Việt không dấu dạng snake_case"

và `V5_FIELD_REGISTRY` có hẳn cột `known35_or_openworld` với một mục OPENWORLD. Nghĩa là
khoá ngoài taxonomy là HÀNH VI ĐƯỢC THIẾT KẾ, không phải lỗi. Đẩy những hàng đó sang
DeepSeek sẽ thổi phồng `fallback_rate` và biến DeepSeek thành người phán xử nhãn — đúng
thứ ta không muốn. Tỉ lệ khoá nằm trong 35 canonical key vẫn được ĐO (xem script
benchmark), nhưng đo là để theo dõi chất lượng, không phải để định tuyến.

VÌ SAO `person_role` SAI KHÔNG KÍCH HOẠT DEEPSEEK
------------------------------------------------
Đo ngày 30/08/2026: `person_role` của model KHÔNG có consumer nào phía sau. `TruongSuyDoan`
không có trường đó, `ParsedField.__slots__` không có, bảng `template_fields` chỉ lưu
`vai_goi_y`. Gọi DeepSeek để chữa một trường không ai đọc là tốn tiền vô ích. Giá trị lạ
được chuẩn hoá về `UNKNOWN` (enum đóng) và ghi lại làm cảnh báo, không định tuyến.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.services.minutes_field_resolver import chuan_hoa_field_key

# Enum đóng của `person_role`, lấy từ hợp đồng nhãn đã đóng băng
# (`Finetune/TemplateParser/benchmarks/golden_v1/label_contract.json`).
PERSON_ROLES: frozenset[str] = frozenset(
    {
        "ABSENT_PARTICIPANT",
        "DOCUMENT_AUTHOR",
        "INVESTOR_REPRESENTATIVE",
        "MEETING_CHAIR",
        "MEETING_ORGANIZER",
        "MEETING_PARTICIPANT",
        "MINUTES_RECORDER",
        "NONE",
        "PARTY_A_REPRESENTATIVE",
        "PARTY_B_REPRESENTATIVE",
        "REPRESENTATIVE",
        "UNKNOWN",
    }
)

FIELD_TYPES: frozenset[str] = frozenset({"text", "date", "currency", "number"})


@dataclass(frozen=True)
class KetQuaKiemTra:
    """Hàng có dùng được không, và nếu không thì vì sao."""

    hop_le: bool
    ly_do: str = ""

    def __bool__(self) -> bool:  # cho phép `if kiem_tra(...):`
        return self.hop_le


HOP_LE = KetQuaKiemTra(True)


def la_khoa_chinh_tac(field_key: str) -> bool:
    """Khoá đã ở dạng chuẩn tắc sẵn (snake_case ASCII không dấu, không rỗng).

    Dùng chính `chuan_hoa_field_key` của resolver làm thước đo thay vì viết regex riêng —
    hai định nghĩa "thế nào là chuẩn tắc" mà lệch nhau thì sớm muộn cũng sinh bug.
    """
    key = (field_key or "").strip()
    return bool(key) and chuan_hoa_field_key(key) == key


def chuan_hoa_person_role(gia_tri: str | None) -> str:
    """Ép về enum đóng. Giá trị ngoài hợp đồng thành `UNKNOWN`, KHÔNG thành `NONE`.

    `NONE` mang nghĩa "ô này không gắn với vai nào" — một khẳng định. `UNKNOWN` mang nghĩa
    "không biết". Model trả `MEMBER` là ta không biết nó định nói gì, chứ không phải nó
    khẳng định ô này vô vai; nuốt thành `NONE` là bịa thêm thông tin.
    """
    raw = (gia_tri or "").strip().upper()
    if not raw:
        return ""
    return raw if raw in PERSON_ROLES else "UNKNOWN"


def kiem_tra_du_doan(du_doan: object) -> KetQuaKiemTra:
    """Hàng Qwen này production dùng được không?

    Nhận bất cứ object nào có các thuộc tính của `TemplatePrediction` (duck typing) để test
    không phải dựng cả pydantic model thật.
    """
    loi = getattr(du_doan, "error", None)
    if loi:
        return KetQuaKiemTra(False, f"rpc_error: {loi}")

    if not getattr(du_doan, "is_placeholder", False):
        # Hàng bị từ chối không mang tải ngữ nghĩa nào — không có gì để sai.
        return HOP_LE

    field_key = getattr(du_doan, "field_key", "") or ""
    if not (field_key or "").strip():
        return KetQuaKiemTra(False, "missing_field_key")
    if not la_khoa_chinh_tac(field_key):
        return KetQuaKiemTra(False, f"field_key_not_canonical: {field_key!r}")

    field_type = (getattr(du_doan, "field_type", None) or "").strip().lower()
    if field_type not in FIELD_TYPES:
        return KetQuaKiemTra(False, f"field_type_unsupported: {field_type!r}")

    return HOP_LE
