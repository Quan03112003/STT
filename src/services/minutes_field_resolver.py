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
  * `confidence` luôn = 1.0 và `needs_review` = False cho trường resolver điền được — không
    phải vì "chắc chắn đúng" mà vì KHÔNG CÓ BƯỚC SUY ĐOÁN NÀO để mà nghi ngờ. Nghi ngờ đã
    được đặt đúng chỗ từ trước: `Fact.needs_review` (Critic) và `TranscriptSegment.needs_review`
    (HITL #1). Fact chưa duyệt không bao giờ tới được đây.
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
from datetime import datetime
from typing import Protocol

from src.agents.nodes.field_mapper import FilledFieldResult
from src.core.logging import get_logger
from src.db.enums import FactType
from src.db.models import Fact, SummaryItem, TemplateField, TranscriptSegment

logger = get_logger(__name__)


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
    "thoi_luong": "thoi_luong",
    "thoi_luong_cuoc_hop": "thoi_luong",
    # -- danh sách --
    "ds_nguoi_tham_du": "nguoi_tham_du",
    "nguoi_tham_du": "nguoi_tham_du",
    "thanh_phan_tham_du": "nguoi_tham_du",
    "cac_thanh_vien_co_mat": "nguoi_tham_du",
    "thanh_vien_co_mat": "nguoi_tham_du",
    "thanh_phan_co_mat": "nguoi_tham_du",
    "nguoi_co_mat": "nguoi_tham_du",
    "danh_sach_tham_du": "nguoi_tham_du",
    "thanh_vien_du_hop": "nguoi_tham_du",
    "ds_quyet_dinh": "quyet_dinh",
    "quyet_dinh": "quyet_dinh",
    "cac_quyet_dinh": "quyet_dinh",
    "ket_luan": "quyet_dinh",
    "ket_luan_cuoc_hop": "quyet_dinh",
    "nghi_quyet": "quyet_dinh",
    "ds_viec_can_lam": "viec_can_lam",
    "viec_can_lam": "viec_can_lam",
    "phan_cong_cong_viec": "viec_can_lam",
    "ds_van_de_ton_dong": "van_de_ton_dong",
    "van_de_ton_dong": "van_de_ton_dong",
    "van_de_con_lai": "van_de_ton_dong",
    "noi_dung_thao_luan": "noi_dung_thao_luan",
    "noi_dung_cuoc_hop": "noi_dung_thao_luan",
    "tom_tat": "noi_dung_thao_luan",
    "noi_dung_trao_doi": "noi_dung_thao_luan",
    "dien_bien_cuoc_hop": "noi_dung_thao_luan",
    "noi_dung_chinh": "noi_dung_thao_luan",
    # -- nội dung tổng hợp đã qua Analyst + Critic --
    "muc_dich": "muc_dich",
    "muc_dich_hop": "muc_dich",
    "muc_dich_cuoc_hop": "muc_dich",
    "muc_dich_chuong_trinh": "muc_dich",
    "chuong_trinh_hop": "muc_dich",
    "noi_dung_hop": "muc_dich",
    "ly_do_hop": "muc_dich",
}

VAI_HOP_LE: frozenset[str] = frozenset(
    {
        "tieu_de",
        "ngay_hop",
        "thoi_luong",
        "nguoi_tham_du",
        "quyet_dinh",
        "viec_can_lam",
        "van_de_ton_dong",
        "noi_dung_thao_luan",
        "muc_dich",
    }
)

# Vai nào cho ra nhiều dòng -> `template_fields.field_type = 'list'` -> `DocumentExporter` bọc
# `docxtpl.Listing`. Dùng chung với `TemplateFieldParser` nên để ở đây, một nguồn sự thật.
_VAI_DANG_DANH_SACH: frozenset[str] = frozenset(
    {"nguoi_tham_du", "quyet_dinh", "viec_can_lam", "van_de_ton_dong", "noi_dung_thao_luan"}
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


def vai_cua_field_key(field_key: str) -> str | None:
    """Trả tên vai, hoặc None nếu không thuộc bộ từ khoá dành riêng."""
    return _VAI_THEO_KEY.get(chuan_hoa_field_key(field_key))


def vai_goi_y_hop_le(vai_goi_y: str | None) -> str | None:
    """Chỉ nhận vai thuộc tập đóng; mọi chuỗi LLM tự bịa đều bị bỏ."""
    vai = (vai_goi_y or "").strip()
    return vai if vai in VAI_HOP_LE else None


def vai_cua_template_field(field: TemplateField) -> str | None:
    """Alias tất định luôn thắng gợi ý LLM; gợi ý chỉ là fallback đã kiểm tập đóng."""
    return vai_cua_field_key(field.field_key) or vai_goi_y_hop_le(field.vai_goi_y)


def la_truong_danh_sach(field_key: str) -> bool:
    """`TemplateFieldParser` gọi để gán `field_type='list'` tất định, không qua LLM."""
    vai = vai_cua_field_key(field_key)
    return vai is not None and vai in _VAI_DANG_DANH_SACH


class MinutesFieldResolver:
    """Không giữ state giữa các lần dùng — tạo mới mỗi lần chạy `fill_document_job`, giống
    quy ước `FieldMapper`/`TemplateFieldParser`/`VoiceprintMatcher`.

    Mọi dữ liệu cần thiết được nạp SẴN và truyền vào `__init__` (không giữ `Session`): resolver
    thuần tính toán, không đụng DB — nhờ đó test được bằng object dựng tay, không cần fixture DB.
    """

    __slots__ = ("_job", "_facts", "_segments", "_summary_items", "_ten_nguoi")

    def __init__(
        self,
        *,
        job: MinutesSource,
        facts: list[Fact],
        segments: list[TranscriptSegment],
        summary_items: list[SummaryItem],
        ten_nguoi: dict[uuid.UUID, str],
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

    def _dien_theo_vai(self, field_key: str, vai: str) -> FilledFieldResult:
        if vai == "tieu_de":
            return self._ket_qua(field_key, self._job.title)
        if vai == "ngay_hop":
            return self._ket_qua(field_key, self._ngay_hop())
        if vai == "thoi_luong":
            return self._ket_qua(field_key, self._thoi_luong())
        if vai == "nguoi_tham_du":
            return self._ket_qua(field_key, self._nguoi_tham_du())
        if vai == "quyet_dinh":
            return self._ket_qua(field_key, self._gach_dau_dong_fact(FactType.DECISION))
        if vai == "viec_can_lam":
            return self._ket_qua(field_key, self._viec_can_lam())
        if vai == "van_de_ton_dong":
            return self._ket_qua(field_key, self._van_de_ton_dong())
        if vai == "noi_dung_thao_luan":
            return self._ket_qua(field_key, self._noi_dung_thao_luan())
        if vai == "muc_dich":
            return self._ket_qua(field_key, self._job.overview)

        # Không thể xảy ra nếu `_VAI_THEO_KEY` và các nhánh trên còn khớp nhau. Log thay vì
        # raise: thêm một bí danh mà quên thêm nhánh thì chỉ mất 1 trường, không hỏng cả lần điền.
        logger.error("MinutesFieldResolver: vai '%s' chưa có nhánh xử lý — bỏ trống", vai)
        return self._ket_qua(field_key, None)

    # ------------------------------------------------------- từng vai một method

    def _ngay_hop(self) -> str | None:
        """Ngày nguồn: audio dùng lúc upload; meeting dùng `meetings.started_at` thật.

        File ghi âm cũ vẫn có thể lệch vì MP3 không mang metadata ngày họp; người dùng sửa tay
        trường hợp đó ở HITL #2. Meeting trực tuyến không có sai lệch này.
        """
        tao_luc = self._job.created_at
        if not isinstance(tao_luc, datetime):
            return None
        return tao_luc.strftime("%d/%m/%Y")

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

    def _gach_dau_dong_fact(self, loai: FactType) -> str | None:
        dong = [f"- {fact.content.strip()}" for fact in self._loc_fact(loai)]
        return "\n".join(dong) if dong else None

    # ------------------------------------------------------------------ tiện ích

    def _loc_fact(self, loai: FactType) -> list[Fact]:
        """`self._facts` ĐÃ được `fill_document_job` lọc `needs_review=False` từ tầng SQL —
        không lọc lại ở đây để tránh hai nơi cùng giữ một luật (dễ lệch khi sửa một bên).
        """
        return [f for f in self._facts if f.type == loai]

    def _ket_qua(self, field_key: str, gia_tri: str | None) -> FilledFieldResult:
        """`confidence`/`needs_review` cố định — xem lý do ở docstring đầu file.

        Trường không có dữ liệu (`gia_tri is None`) vẫn trả về với `value=None` chứ không bị
        bỏ qua: `_ghi_ket_qua_dien` cần có hàng để màn HITL #2 hiện "Chưa tìm thấy trong cuộc
        họp" — đúng nguyên tắc doc 18 §2.4, trống PHẢI thấy được, không được im lặng.
        """
        return FilledFieldResult(
            field_key=field_key,
            value=gia_tri,
            confidence=1.0 if gia_tri else 0.0,
            needs_review=gia_tri is None,
            source_fact_id=None,
            candidates=[],
        )


def _khoa_thoi_gian(seg: TranscriptSegment) -> int:
    """Key sắp xếp tách riêng thành hàm (không `lambda`) — ràng buộc OOP của dự án."""
    return seg.start_ms or 0


def _khoa_thu_tu(item: SummaryItem) -> int:
    return item.order_index or 0
