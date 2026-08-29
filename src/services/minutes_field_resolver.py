"""Minutes Field Resolver — điền các trường của mẫu **biên bản cuộc họp** bằng dữ liệu ĐÃ CÓ
CẤU TRÚC trong DB. Xem docs/planning/minutes_autofill_plan.md §2.

=== VÌ SAO KHÔNG GỌI LLM Ở ĐÂY (khác hẳn `FieldMapper`) ===

`FieldMapper` (hợp đồng) phải: hỏi LLM tìm ứng viên -> nhận `raw_quote` -> đối chiếu ngược
`_kiem_tra_verbatim` -> chấm `plausibility`. Cả chuỗi đó tồn tại CHỈ VÌ giá trị hợp đồng (mã số
thuế, tên pháp nhân, số tiền) nằm rải rác trong lời nói tự do, không có chỗ nào trong schema
nói "đây là mã số thuế".

Biên bản thì ngược lại: `SELECT * FROM facts WHERE type='decision'` CHÍNH LÀ mục "Các quyết
định". Dữ liệu đã có nhãn sẵn từ bước Fact Extractor + Critic. Đưa LLM vào đây không thêm được
thông tin nào mà chỉ thêm đúng một thứ: khả năng bịa. Cùng triết lý `PIPELINE.md` §0 và
`Highlighter` (bước reduce 100% Python) — chỗ nào dữ liệu đã tất định thì giữ nó tất định.

Hệ quả kéo theo, cố ý:
  * Metadata tất định có `confidence` = 1.0. Giá trị từ AI, nội dung tổng hợp và danh tính
    người nói chưa phân giải vẫn phải qua HITL #2; bộ lọc `Fact.needs_review=False` chỉ loại
    fact mà Critic đã đánh dấu yếu, không chứng minh fact còn lại đã được con người duyệt.
  * `candidates` luôn rỗng — "Top-5 ứng viên" cho một danh sách TỔNG HỢP là vô nghĩa (ứng viên
    thay thế cho "danh sách 4 quyết định" sẽ là gì?). FE hiện dòng xuất xứ thay cho dropdown.

=== TRƯỜNG KHÔNG NHẬN RA THÌ TRẢ LẠI, KHÔNG NUỐT ===

`giai_quyet()` trả về (kết quả, trường-còn-lại). Mẫu do người dùng tự soạn nên chắc chắn có
biến ngoài bộ từ khoá (`{{dia_diem}}`, `{{nguoi_ky}}`...). Những biến đó rơi xuống `FieldMapper`
đúng như luồng hợp đồng — chất lượng bằng hiện tại, không tệ hơn. Im lặng bỏ trống chúng mới là
lỗi (xem doc 18 §2.4: trạng thái "không tìm thấy" phải hiện rõ, không được trông như hỏng).
"""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol
from zoneinfo import ZoneInfo

from src.agents.nodes.field_mapper import (
    KHONG_CO_NGUON,
    TRUONG_HINH_DANG,
    TRUONG_NHAY_CAM,
    FilledFieldResult,
    ReasonCode,
)
from src.config import get_settings
from src.core.logging import get_logger
from src.db.enums import ClaimType, FactType
from src.db.models import Citation, Fact, SummaryItem, TemplateField, TranscriptSegment

logger = get_logger(__name__)


class FieldRole(StrEnum):
    """Tập vai đóng; value giữ nguyên chuỗi đang persist trong `vai_goi_y`."""

    TIEU_DE = "tieu_de"
    NGAY_HOP = "ngay_hop"
    # Bốn vai dưới đây tách nhỏ NGAY_HOP cho câu mở đầu chuẩn của biên bản hành chính VN:
    # "Hôm nay vào hồi …… giờ …… phút, ngày …… tháng …… năm ……". Ô đó cần đúng MỘT con số,
    # nhét cả chuỗi "26/08/2026" của NGAY_HOP vào sẽ ra "ngày 26/08/2026 tháng ...".
    GIO = "gio"
    PHUT = "phut"
    NGAY = "ngay"
    THANG = "thang"
    NAM = "nam"
    THOI_LUONG = "thoi_luong"
    NGUOI_THAM_DU = "nguoi_tham_du"
    QUYET_DINH = "quyet_dinh"
    KET_LUAN = "ket_luan"
    VIEC_CAN_LAM = "viec_can_lam"
    VAN_DE_TON_DONG = "van_de_ton_dong"
    NOI_DUNG_THAO_LUAN = "noi_dung_thao_luan"
    Y_KIEN_PHAT_BIEU = "y_kien_phat_bieu"
    MUC_DICH = "muc_dich"


class MinutesSource(Protocol):
    """Metadata tối thiểu mà resolver cần, không phụ thuộc ORM nguồn."""

    title: str
    created_at: datetime | None
    duration_sec: int | None
    overview: str | None

# --- Bộ từ khoá dành riêng: field_key (đã chuẩn hoá) -> tên "vai" nội bộ ---
#
# Khớp TUYỆT ĐỐI sau chuẩn hoá, KHÔNG đoán mò: người soạn mẫu hoặc dùng đúng tên này (tải mẫu
# chuẩn qua `GET /contracts/templates/starter`) hoặc không. Nửa vời — "tên gần giống thì chắc
# là nó" — là cách nhanh nhất để một biến `{{ds_quyet_dinh_cu}}` bị điền nhầm nội dung.
#
# Nhiều bí danh cho cùng một vai là CÓ CHỦ ĐÍCH: cùng một khái niệm người Việt viết nhiều kiểu
# ("người tham dự" / "thành phần tham dự"), và ép họ nhớ đúng một chuỗi là ma sát vô ích.
_VAI_THEO_KEY: dict[str, str] = {
    # -- metadata cuộc họp --
    "tieu_de_cuoc_hop": "tieu_de",
    "ten_cuoc_hop": "tieu_de",
    "tieu_de": "tieu_de",
    "ngay_hop": "ngay_hop",
    "thoi_gian_hop": "ngay_hop",
    # Nhãn nguyên văn Mẫu 1.9 (Phụ lục III NĐ 30/2020). Ô này là MỘT chỗ điền cho cả thời
    # điểm, nên gán vai `ngay_hop` (chuỗi ngày giờ đã ghép) chứ không tách gio/phut/ngay.
    "thoi_gian_bat_dau": "ngay_hop",
    "gio": "gio",
    "gio_hop": "gio",
    "gio_bat_dau": "gio",
    "phut": "phut",
    "ngay": "ngay",
    "thang": "thang",
    "nam": "nam",
    "thoi_luong": "thoi_luong",
    "thoi_luong_cuoc_hop": "thoi_luong",
    # -- danh sách --
    "ds_nguoi_tham_du": "nguoi_tham_du",
    "nguoi_tham_du": "nguoi_tham_du",
    "thanh_phan_tham_du": "nguoi_tham_du",
    "cac_thanh_vien_co_mat": "nguoi_tham_du",
    "cac_thanh_vien_du_hop": "nguoi_tham_du",
    "thanh_vien_co_mat": "nguoi_tham_du",
    "thanh_phan_co_mat": "nguoi_tham_du",
    "nguoi_co_mat": "nguoi_tham_du",
    "danh_sach_tham_du": "nguoi_tham_du",
    "thanh_vien_du_hop": "nguoi_tham_du",
    "ds_quyet_dinh": "quyet_dinh",
    "quyet_dinh": "quyet_dinh",
    "cac_quyet_dinh": "quyet_dinh",
    "cac_quyet_dinh_da_duoc_thong_qua": "quyet_dinh",
    "cac_quyet_dinh_duoc_thong_qua": "quyet_dinh",
    "cac_noi_dung_da_duoc_thong_qua": "quyet_dinh",
    "ket_luan": "ket_luan",
    "ket_luan_cuoc_hop": "ket_luan",
    "nghi_quyet": "quyet_dinh",
    "ds_viec_can_lam": "viec_can_lam",
    "viec_can_lam": "viec_can_lam",
    "phan_cong_cong_viec": "viec_can_lam",
    "ds_van_de_ton_dong": "van_de_ton_dong",
    "van_de_ton_dong": "van_de_ton_dong",
    "van_de_con_lai": "van_de_ton_dong",
    "noi_dung_thao_luan": "noi_dung_thao_luan",
    "noi_dung_cuoc_hop": "noi_dung_thao_luan",
    "noi_dung_theo_dien_bien_cuoc_hop_hoi_nghi_hoi_thao": "noi_dung_thao_luan",
    "tom_tat": "noi_dung_thao_luan",
    "noi_dung_trao_doi": "noi_dung_thao_luan",
    "dien_bien_cuoc_hop": "noi_dung_thao_luan",
    "noi_dung_chinh": "noi_dung_thao_luan",
    "y_kien_phat_bieu": "y_kien_phat_bieu",
    "y_kien_phat_bieu_cua_tung_thanh_vien": "y_kien_phat_bieu",
    "y_kien_phat_bieu_cua_tung_thanh_vien_du_hop": "y_kien_phat_bieu",
    "y_kien_cua_tung_thanh_vien": "y_kien_phat_bieu",
    "y_kien_tung_thanh_vien": "y_kien_phat_bieu",
    "y_kien_cac_thanh_vien": "y_kien_phat_bieu",
    "cac_y_kien_phat_bieu": "y_kien_phat_bieu",
    "y_kien_thanh_vien_du_hop": "y_kien_phat_bieu",
    "cac_van_de_duoc_thao_luan": "noi_dung_thao_luan",
    "cac_van_de_duoc_thao_luan_va_bieu_quyet_tai_cuoc_hop": "noi_dung_thao_luan",
    "cac_van_de_thao_luan": "noi_dung_thao_luan",
    # -- nội dung tổng hợp đã qua Analyst + Critic --
    "muc_dich": "muc_dich",
    "muc_dich_hop": "muc_dich",
    "muc_dich_cuoc_hop": "muc_dich",
    "muc_dich_chuong_trinh": "muc_dich",
    "chuong_trinh_hop": "muc_dich",
    "noi_dung_hop": "muc_dich",
    "ly_do_hop": "muc_dich",
    "muc_dich_chuong_trinh_va_noi_dung_hop": "muc_dich",
    "muc_dich_va_noi_dung_hop": "muc_dich",
    "muc_dich_chuong_trinh_hop": "muc_dich",
}

VAI_HOP_LE: frozenset[str] = frozenset(vai.value for vai in FieldRole)

# Vai -> khoá CHÍNH TẮC để đặt tên biến khi bộ quét tự sinh trường (`MinutesSectionScanner`:
# mẫu chỉ có nhãn tiếng Việt, không có `{{ten_bien}}` nào để lấy tên).
#
# Phải là một khoá CÓ MẶT trong `_VAI_THEO_KEY` ở trên, nếu không thì trường sinh ra sẽ không
# tự khớp lại vai của chính nó — `_kiem_tra_khoa_chinh_tac` bên dưới chặn sai sót đó ngay lúc
# import chứ không để phát hiện muộn ở runtime.
KHOA_CHINH_TAC_THEO_VAI: dict[FieldRole, str] = {
    FieldRole.TIEU_DE: "tieu_de_cuoc_hop",
    FieldRole.NGAY_HOP: "ngay_hop",
    FieldRole.GIO: "gio",
    FieldRole.PHUT: "phut",
    FieldRole.NGAY: "ngay",
    FieldRole.THANG: "thang",
    FieldRole.NAM: "nam",
    FieldRole.THOI_LUONG: "thoi_luong",
    FieldRole.NGUOI_THAM_DU: "ds_nguoi_tham_du",
    FieldRole.QUYET_DINH: "ds_quyet_dinh",
    FieldRole.KET_LUAN: "ket_luan",
    FieldRole.VIEC_CAN_LAM: "ds_viec_can_lam",
    FieldRole.VAN_DE_TON_DONG: "ds_van_de_ton_dong",
    FieldRole.NOI_DUNG_THAO_LUAN: "noi_dung_thao_luan",
    FieldRole.Y_KIEN_PHAT_BIEU: "y_kien_phat_bieu",
    FieldRole.MUC_DICH: "muc_dich",
}

# Vai nào cho ra nhiều dòng -> `template_fields.field_type = 'list'` -> `DocumentExporter` bọc
# `docxtpl.Listing`. Dùng chung với `TemplateFieldParser` nên để ở đây, một nguồn sự thật.
_VAI_DANG_DANH_SACH: frozenset[str] = frozenset(
    {"nguoi_tham_du", "quyet_dinh", "ket_luan", "viec_can_lam", "van_de_ton_dong",
     "noi_dung_thao_luan", "y_kien_phat_bieu"}
)


def chuan_hoa_field_key(field_key: str) -> str:
    """Bỏ dấu tiếng Việt + hạ chữ thường + gộp mọi ký tự ngăn cách về `_`.

    Để `{{Ngày họp}}`, `{{ngay-hop}}`, `{{NGAY_HOP}}` cùng khớp một vai. Hàm module-level
    (không phải method) vì `TemplateFieldParser` cũng cần dùng, và nó không có instance
    resolver nào trong tay lúc parse mẫu.
    """
    khong_dau = unicodedata.normalize("NFD", field_key)
    khong_dau = "".join(c for c in khong_dau if unicodedata.category(c) != "Mn")
    # 'đ' không phải tổ hợp dấu nên NFD không tách được — phải thay tay.
    khong_dau = khong_dau.replace("đ", "d").replace("Đ", "D")

    ky_tu: list[str] = []
    for c in khong_dau.casefold():
        ky_tu.append(c if c.isalnum() else "_")
    return "_".join(phan for phan in "".join(ky_tu).split("_") if phan)


def vai_cua_field_key(field_key: str) -> FieldRole | None:
    """Trả tên vai, hoặc None nếu không thuộc bộ từ khoá dành riêng."""
    vai = _VAI_THEO_KEY.get(chuan_hoa_field_key(field_key))
    return FieldRole(vai) if vai is not None else None


def vai_goi_y_hop_le(vai_goi_y: str | None) -> FieldRole | None:
    """Chỉ nhận vai thuộc tập đóng; mọi chuỗi LLM tự bịa đều bị bỏ."""
    vai = (vai_goi_y or "").strip()
    return FieldRole(vai) if vai in VAI_HOP_LE else None


def vai_cua_template_field(field: TemplateField) -> FieldRole | None:
    """Alias tất định luôn thắng gợi ý LLM; gợi ý chỉ là fallback đã kiểm tập đóng."""
    vai_tat_dinh = vai_cua_field_key(field.field_key)
    if vai_tat_dinh is not None:
        return vai_tat_dinh
    key = chuan_hoa_field_key(field.field_key)
    if key in KHONG_CO_NGUON or key in TRUONG_NHAY_CAM or key in TRUONG_HINH_DANG:
        return None
    return vai_goi_y_hop_le(field.vai_goi_y)


def la_truong_danh_sach(field_key: str) -> bool:
    """`TemplateFieldParser` gọi để gán `field_type='list'` tất định, không qua LLM."""
    vai = vai_cua_field_key(field_key)
    return vai is not None and vai in _VAI_DANG_DANH_SACH


def _kiem_tra_khoa_chinh_tac() -> None:
    """Bắt lỗi lúc import: mọi vai phải có khoá chính tắc, và khoá đó phải khớp lại đúng vai.

    Không có bước này thì thêm một `FieldRole` mới mà quên `KHOA_CHINH_TAC_THEO_VAI` sẽ nổ
    `KeyError` ở giữa một RQ job (`parse_template_job`) — nơi lỗi bị nuốt thành
    `status=failed` với thông báo "File có thể hỏng", tức đổ oan cho file của người dùng.
    """
    for vai in FieldRole:
        khoa = KHOA_CHINH_TAC_THEO_VAI.get(vai)
        if khoa is None:
            raise RuntimeError(f"KHOA_CHINH_TAC_THEO_VAI thiếu vai '{vai.value}'")
        if vai_cua_field_key(khoa) is not vai:
            raise RuntimeError(
                f"Khoá chính tắc '{khoa}' của vai '{vai.value}' không có trong _VAI_THEO_KEY"
            )


_kiem_tra_khoa_chinh_tac()


class MinutesFieldResolver:
    """Không giữ state giữa các lần dùng — tạo mới mỗi lần chạy `fill_document_job`, giống
    quy ước `FieldMapper`/`TemplateFieldParser`/`VoiceprintMatcher`.

    Mọi dữ liệu cần thiết được nạp SẴN và truyền vào `__init__` (không giữ `Session`): resolver
    thuần tính toán, không đụng DB — nhờ đó test được bằng object dựng tay, không cần fixture DB.
    """

    __slots__ = (
        "_job", "_facts", "_segments", "_summary_items", "_ten_nguoi", "_trich_dan"
    )

    def __init__(
        self,
        *,
        job: MinutesSource,
        facts: list[Fact],
        segments: list[TranscriptSegment],
        summary_items: list[SummaryItem],
        ten_nguoi: dict[uuid.UUID, str],
        trich_dan: list[Citation] | None = None,
    ) -> None:
        """`ten_nguoi` gộp CHUNG hai nguồn tên vào một map `id -> họ tên`:
        `persons.id` (người nói nhận ra bằng vân giọng) và `users.id` (chủ nhiệm việc trong
        `facts.owner_user_id`). Hai loại id này là UUID rời nhau, không đụng nhau, nên gộp
        một map rẻ hơn truyền hai map rồi phải nhớ tra đúng cái nào ở đâu.
        """
        self._job = job
        self._facts = facts
        self._segments = segments
        self._summary_items = summary_items
        self._ten_nguoi = ten_nguoi
        # Trích dẫn `summary_item -> transcript_segment`. Đây là ĐƯỜNG DUY NHẤT nối một ý tóm
        # tắt về lại người đã nói ra nó — `SummaryItem` không có cột người nói, `Fact` cũng
        # không. Mặc định rỗng để mọi caller cũ (và test dựng object bằng tay) chạy nguyên vẹn;
        # thiếu nó thì `_y_kien_phat_bieu` trả None chứ KHÔNG đoán bừa.
        self._trich_dan = list(trich_dan or ())

    # ---------------------------------------------------------------- điểm vào

    def giai_quyet(
        self, fields: list[TemplateField]
    ) -> tuple[list[FilledFieldResult], list[TemplateField]]:
        """Trả `(kết quả cho trường nhận ra, danh sách trường KHÔNG nhận ra)`.

        Thứ tự trường trong kết quả không quan trọng — `_ghi_ket_qua_dien` tra theo
        `field_key`, không theo vị trí.
        """
        da_dien: list[FilledFieldResult] = []
        con_lai: list[TemplateField] = []

        for field in fields:
            vai = vai_cua_template_field(field)
            if vai is None:
                con_lai.append(field)
                continue
            da_dien.append(self._dien_theo_vai(field.field_key, vai))

        logger.info(
            "MinutesFieldResolver: điền %d/%d trường bằng dữ liệu có cấu trúc, %d trường "
            "chuyển cho FieldMapper",
            len(da_dien),
            len(fields),
            len(con_lai),
        )
        return da_dien, con_lai

    def _dien_theo_vai(self, field_key: str, vai: FieldRole) -> FilledFieldResult:
        bo_xu_ly: dict[FieldRole, Callable[[], str | None]] = {
            FieldRole.TIEU_DE: self._tieu_de,
            FieldRole.NGAY_HOP: self._ngay_hop,
            FieldRole.GIO: self._gio,
            FieldRole.PHUT: self._phut,
            FieldRole.NGAY: self._ngay,
            FieldRole.THANG: self._thang,
            FieldRole.NAM: self._nam,
            FieldRole.THOI_LUONG: self._thoi_luong,
            FieldRole.NGUOI_THAM_DU: self._nguoi_tham_du,
            FieldRole.QUYET_DINH: self._quyet_dinh,
            FieldRole.KET_LUAN: self._ket_luan,
            FieldRole.VIEC_CAN_LAM: self._viec_can_lam,
            FieldRole.VAN_DE_TON_DONG: self._van_de_ton_dong,
            FieldRole.NOI_DUNG_THAO_LUAN: self._noi_dung_thao_luan,
            FieldRole.Y_KIEN_PHAT_BIEU: self._y_kien_phat_bieu,
            FieldRole.MUC_DICH: self._muc_dich,
        }
        xu_ly = bo_xu_ly.get(vai)
        if xu_ly is None:
            logger.error("MinutesFieldResolver: vai '%s' chưa có nhánh xử lý — bỏ trống", vai)
            return self._ket_qua(field_key, None)
        gia_tri = xu_ly()
        needs_review = False
        reason_code = ReasonCode.DETERMINISTIC_SOURCE
        if vai in {
            FieldRole.QUYET_DINH,
            FieldRole.KET_LUAN,
            FieldRole.VIEC_CAN_LAM,
            FieldRole.VAN_DE_TON_DONG,
        }:
            needs_review = True
            reason_code = ReasonCode.AI_GENERATED_VALUE
        elif vai in {
            FieldRole.NOI_DUNG_THAO_LUAN,
            FieldRole.Y_KIEN_PHAT_BIEU,
            FieldRole.MUC_DICH,
        }:
            needs_review = True
            reason_code = ReasonCode.SYNTHESIZED_VALUE
        elif vai is FieldRole.NGUOI_THAM_DU and self._co_nhan_nguoi_noi_tho():
            needs_review = True
            reason_code = ReasonCode.UNRESOLVED_IDENTITY
        result = self._ket_qua(
            field_key,
            gia_tri,
            needs_review=needs_review,
            reason_code=reason_code,
        )
        logger.info(
            "Fill decision field_key=%s role=%s resolver=minutes "
            "has_source_fact=%s evidence_strength=%s reason_code=%s "
            "needs_review=%s decision=%s",
            field_key,
            vai.value,
            False,
            result.evidence_strength.value,
            result.reason_code.value,
            result.needs_review,
            "EMPTY" if result.value is None else "REVIEW" if result.needs_review else "AUTO_FILL",
        )
        return result

    # ------------------------------------------------------- từng vai một method

    def _tieu_de(self) -> str | None:
        return self._job.title

    def _quyet_dinh(self) -> str | None:
        return self._gach_dau_dong_fact(FactType.DECISION)

    def _ket_luan(self) -> str | None:
        """Vai riêng cho field_key "kết luận"/"kết luận cuộc họp" — KHÔNG dùng chung xử lý
        với `_quyet_dinh`.

        Lý do tách: đo được trên dữ liệu thật (10 cuộc họp mẫu, `docs/architecture` review
        2026-08-25) — 9/10 cuộc họp không có `Fact.type=DECISION` nào, vì bản chất là buổi
        trao đổi/mentor/Q&A chứ không phải họp ra quyết định. Nếu dùng chung `_quyet_dinh`,
        mục "Kết luận cuộc họp" của mẫu do người dùng tự soạn (`biên bản chung.doc`) sẽ trống
        oan ở phần lớn trường hợp, dù "kết luận" trong văn phong hành chính VN rộng hơn
        "quyết định" — nó chấp nhận một bản TỔNG KẾT nội dung ngay cả khi không ai chốt gì.

        Ưu tiên quyết định thật khi có (đúng nghĩa hẹp của "kết luận" ở cuộc họp CÓ ra quyết
        định); không có thì rơi về `overview` — cùng nguồn với `_muc_dich`, đã qua Analyst.
        """
        quyet_dinh = self._gach_dau_dong_fact(FactType.DECISION)
        return quyet_dinh if quyet_dinh else self._job.overview

    def _muc_dich(self) -> str | None:
        return self._job.overview

    def _moc_bat_dau(self) -> datetime | None:
        """Mốc bắt đầu, ĐÃ ĐỔI VỀ MÚI GIỜ HIỂN THỊ.

        DB lưu UTC (Postgres `timestamptz`). Trước đây chỗ này `strftime` thẳng trên giá trị
        UTC, nên biên bản ghi giờ UTC: cuộc họp lúc 05:26 sáng 30/08 giờ Việt Nam ra
        "22 giờ ngày 29 tháng 08" — lệch 7 tiếng và SAI HẲN MỘT NGÀY. Biên bản sai ngày thì
        không còn giá trị pháp lý nào, nên đây không phải chuyện làm đẹp.

        Mốc naive (không mang tzinfo) được coi là UTC — đúng quy ước của mọi chỗ khác trong
        `src/services` (xem `auth_service._bao_dam_utc`).
        """
        tao_luc = self._job.created_at
        if not isinstance(tao_luc, datetime):
            return None
        if tao_luc.tzinfo is None:
            tao_luc = tao_luc.replace(tzinfo=UTC)
        try:
            return tao_luc.astimezone(ZoneInfo(get_settings().display_timezone))
        except Exception:
            # Tên múi giờ sai / thiếu tzdata: thà ghi UTC còn hơn không ghi được gì, nhưng
            # phải để lại dấu vết chứ không im lặng.
            logger.warning(
                "Múi giờ hiển thị %r không dùng được — biên bản sẽ ghi giờ UTC",
                get_settings().display_timezone,
            )
            return tao_luc

    def _ngay_hop(self) -> str | None:
        """Ngày nguồn: audio dùng lúc upload; meeting dùng `meetings.started_at` thật.

        File ghi âm cũ vẫn có thể lệch vì MP3 không mang metadata ngày họp; người dùng sửa tay
        trường hợp đó ở HITL #2. Meeting trực tuyến không có sai lệch này.
        """
        moc = self._moc_bat_dau()
        return moc.strftime("%d/%m/%Y") if moc else None

    def _mot_phan_thoi_gian(self, dinh_dang: str) -> str | None:
        """Một mảnh của mốc thời gian bắt đầu, theo `strftime`. Cùng nguồn `created_at` với
        `_ngay_hop` nên thừa hưởng đúng cảnh báo ở đó: audio dùng lúc upload, có thể lệch ngày
        họp thật; người dùng sửa tay ở HITL #2."""
        moc = self._moc_bat_dau()
        return moc.strftime(dinh_dang) if moc else None

    def _gio(self) -> str | None:
        return self._mot_phan_thoi_gian("%H")

    def _phut(self) -> str | None:
        return self._mot_phan_thoi_gian("%M")

    def _ngay(self) -> str | None:
        return self._mot_phan_thoi_gian("%d")

    def _thang(self) -> str | None:
        return self._mot_phan_thoi_gian("%m")

    def _nam(self) -> str | None:
        return self._mot_phan_thoi_gian("%Y")

    def _thoi_luong(self) -> str | None:
        giay = self._job.duration_sec
        if giay is None or giay <= 0:
            return None

        tong_phut = int(giay) // 60
        gio, phut = divmod(tong_phut, 60)
        if gio > 0 and phut > 0:
            return f"{gio} giờ {phut} phút"
        if gio > 0:
            return f"{gio} giờ"
        if phut > 0:
            return f"{phut} phút"
        return "dưới 1 phút"

    def _nguoi_tham_du(self) -> str | None:
        """Người nói distinct theo thứ tự XUẤT HIỆN trong cuộc họp, không phải theo bảng chữ cái.

        Ưu tiên tên thật từ `persons` (audio) hoặc nhãn thành viên dựng từ `users` (meeting),
        chưa nhận ra thì dùng nhãn thô `SPEAKER_01`. CỐ Ý không lọc bỏ nhãn thô: bỏ đi thì
        biên bản thiếu người mà không ai biết; để lại thì người dùng thấy ngay để sửa.
        """
        ten_theo_thu_tu: list[str] = []
        da_thay: set[str] = set()

        for seg in sorted(self._segments, key=_khoa_thoi_gian):
            ten = self._ten_nguoi_noi(seg)
            if ten is None or ten in da_thay:
                continue
            da_thay.add(ten)
            ten_theo_thu_tu.append(ten)

        if not ten_theo_thu_tu:
            return None
        return "\n".join(f"- {ten}" for ten in ten_theo_thu_tu)

    def _co_nhan_nguoi_noi_tho(self) -> bool:
        return any(
            (self._ten_nguoi_noi(seg) or "").upper().startswith("SPEAKER_")
            for seg in self._segments
        )

    def _ten_nguoi_noi(self, seg: TranscriptSegment) -> str | None:
        person_id = getattr(seg, "speaker_person_id", None)
        if person_id is not None:
            ten = self._ten_nguoi.get(person_id)
            if ten:
                return ten
        speaker_user_id = getattr(seg, "speaker_user_id", None)
        if speaker_user_id is not None:
            ten = self._ten_nguoi.get(speaker_user_id)
            if ten:
                return ten
        nhan = (seg.speaker_label or "").strip()
        return nhan or None

    def _viec_can_lam(self) -> str | None:
        """Mỗi việc một dòng, kèm người nhận + hạn khi có. Định dạng:
        `- <nội dung> (Người thực hiện: X — Hạn: dd/mm/yyyy)`
        """
        dong: list[str] = []
        for fact in self._loc_fact(FactType.COMMITMENT):
            phu: list[str] = []
            nguoi = self._ten_nguoi.get(fact.owner_user_id) if fact.owner_user_id else None
            if nguoi:
                phu.append(f"Người thực hiện: {nguoi}")
            if fact.due_date is not None:
                phu.append(f"Hạn: {fact.due_date.strftime('%d/%m/%Y')}")

            noi_dung = fact.content.strip()
            dong.append(f"- {noi_dung} ({' — '.join(phu)})" if phu else f"- {noi_dung}")

        return "\n".join(dong) if dong else None

    def _van_de_ton_dong(self) -> str | None:
        """Gộp `open_question` + `risk` — biên bản thường có MỘT mục "vấn đề tồn đọng" chứ
        không tách "câu hỏi mở" với "rủi ro" thành hai mục riêng. Gắn tiền tố phân biệt để
        thông tin loại không bị mất khi gộp.
        """
        dong: list[str] = []
        for fact in self._loc_fact(FactType.OPEN_QUESTION):
            dong.append(f"- (Còn bỏ ngỏ) {fact.content.strip()}")
        for fact in self._loc_fact(FactType.RISK):
            dong.append(f"- (Rủi ro) {fact.content.strip()}")
        return "\n".join(dong) if dong else None

    def _noi_dung_thao_luan(self) -> str | None:
        """Dùng `summary_items` (đã qua Analyst + Critic, có `citations` riêng) chứ KHÔNG phải
        `facts` type=`info`: summary_items chính là bản tóm tắt theo chủ đề mà hệ thống đã dựng
        cho màn tóm tắt — dựng lại từ facts sẽ ra một bản khác, mâu thuẫn với thứ người dùng
        vừa đọc và duyệt ở màn trước.
        """
        dong: list[str] = []
        for item in sorted(self._summary_items, key=_khoa_thu_tu):
            noi_dung = item.content.strip()
            chu_de = (item.topic or "").strip()
            dong.append(f"- {chu_de}: {noi_dung}" if chu_de else f"- {noi_dung}")
        return "\n".join(dong) if dong else None

    def _y_kien_phat_bieu(self) -> str | None:
        """Mục "Ý kiến phát biểu của từng thành viên dự họp" — gom ý tóm tắt THEO NGƯỜI NÓI.

        Khác `_noi_dung_thao_luan` ở trục gom: mục kia gom theo CHỦ ĐỀ ("đã bàn những gì"),
        mục này gom theo NGƯỜI ("ai nói gì") — biên bản hành chính VN cần cả hai, và mục ý kiến
        là mục có giá trị pháp lý riêng (ghi nhận phát biểu của từng thành viên).

        Đường nối người nói: `SummaryItem` -> `Citation` (claim_type=summary_item,
        source_type=transcript_segment) -> `TranscriptSegment.speaker_*`. Không có cột nào nối
        thẳng ý tóm tắt về người nói, nên thiếu `trich_dan` là KHÔNG suy ra được — lúc đó trả
        `None` để mục bỏ trống cho thư ký, tuyệt đối không đoán.

        Một ý có trích dẫn từ nhiều người thì tính cho người có đoạn SỚM NHẤT — người nêu ra ý
        đó. Chia cho tất cả sẽ nhân bản cùng một câu dưới nhiều tên, đọc như thể mỗi người đều
        phát biểu y hệt nhau.
        """
        doan_theo_id = {seg.id: seg for seg in self._segments}

        # summary_item.id -> (start_ms sớm nhất, tên người nói)
        nguoi_theo_y: dict[uuid.UUID, tuple[int, str]] = {}
        for tr in self._trich_dan:
            if tr.claim_type != ClaimType.SUMMARY_ITEM.value:
                continue
            seg = doan_theo_id.get(tr.source_id)
            if seg is None:
                continue
            ten = self._ten_nguoi_noi(seg)
            if not ten:
                continue
            moc = tr.start_ms if tr.start_ms is not None else (seg.start_ms or 0)
            cu = nguoi_theo_y.get(tr.claim_id)
            if cu is None or moc < cu[0]:
                nguoi_theo_y[tr.claim_id] = (moc, ten)

        if not nguoi_theo_y:
            return None

        # Giữ thứ tự người theo lần phát biểu ĐẦU TIÊN trong cuộc họp, không theo bảng chữ cái
        # — biên bản đọc theo diễn biến, cùng lý do `_nguoi_tham_du` sắp theo thứ tự xuất hiện.
        thu_tu_nguoi: dict[str, int] = {}
        y_theo_nguoi: dict[str, list[str]] = {}
        for item in sorted(self._summary_items, key=_khoa_thu_tu):
            ghi_nhan = nguoi_theo_y.get(item.id)
            if ghi_nhan is None:
                continue
            moc, ten = ghi_nhan
            thu_tu_nguoi.setdefault(ten, moc)
            y_theo_nguoi.setdefault(ten, []).append(item.content.strip())

        if not y_theo_nguoi:
            return None

        dong: list[str] = []
        for ten in sorted(y_theo_nguoi, key=thu_tu_nguoi.__getitem__):
            dong.append(f"{ten}:")
            dong.extend(f"   - {y}" for y in y_theo_nguoi[ten])
        return "\n".join(dong)

    def _gach_dau_dong_fact(self, loai: FactType) -> str | None:
        dong = [f"- {fact.content.strip()}" for fact in self._loc_fact(loai)]
        return "\n".join(dong) if dong else None

    # ------------------------------------------------------------------ tiện ích

    def _loc_fact(self, loai: FactType) -> list[Fact]:
        """`self._facts` ĐÃ được `fill_document_job` lọc `needs_review=False` từ tầng SQL —
        không lọc lại ở đây để tránh hai nơi cùng giữ một luật (dễ lệch khi sửa một bên).
        """
        return [f for f in self._facts if f.type == loai]

    def _ket_qua(
        self,
        field_key: str,
        gia_tri: str | None,
        *,
        needs_review: bool = False,
        reason_code: ReasonCode = ReasonCode.DETERMINISTIC_SOURCE,
    ) -> FilledFieldResult:
        """Dựng kết quả với policy review đã được caller xác định.

        Trường không có dữ liệu (`gia_tri is None`) vẫn trả về với `value=None` chứ không bị
        bỏ qua: `_ghi_ket_qua_dien` cần có hàng để màn HITL #2 hiện "Chưa tìm thấy trong cuộc
        họp" — đúng nguyên tắc doc 18 §2.4, trống PHẢI thấy được, không được im lặng.
        """
        return FilledFieldResult(
            field_key=field_key,
            value=gia_tri,
            confidence=1.0 if gia_tri else 0.0,
            needs_review=needs_review or gia_tri is None,
            source_fact_id=None,
            candidates=[],
            reason_code=(ReasonCode.NO_SOURCE_AVAILABLE if gia_tri is None else reason_code),
        )


def _khoa_thoi_gian(seg: TranscriptSegment) -> int:
    """Key sắp xếp tách riêng thành hàm (không `lambda`) — ràng buộc OOP của dự án."""
    return seg.start_ms or 0


def _khoa_thu_tu(item: SummaryItem) -> int:
    return item.order_index or 0
