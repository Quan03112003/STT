"""Template Field Parser — nhận diện biến trong mẫu hợp đồng/biên bản `.docx`.

Nhánh Jinja2 dùng `docxtpl` để liệt kê chính xác biến thật. Parser V2 có thêm nhánh heuristic
được khóa sau cờ cấu hình: Python tìm vị trí placeholder, LLM chỉ đặt tên và được phép từ
chối. Hai nguồn không bao giờ được trộn trong cùng một mẫu.

LLM CHỈ làm việc PHỤ: đặt nhãn tiếng Việt dễ đọc + đoán field_type cho biến đã có sẵn tên thô
(vd `ten_ben_a` -> "Tên bên A"). Sai ở bước này chỉ làm nhãn hiển thị xấu, KHÔNG làm sai cấu
trúc dữ liệu — đó là lý do tách hẳn hai bước, không để LLM tự "phát hiện" biến.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agents.nodes.placeholder_scanner import (
    PlaceholderHit,
    PlaceholderPosition,
    PlaceholderScanner,
)
from src.config import get_settings
from src.core.logging import get_logger
from src.services.llm import ainvoke_ket_qua, get_structured_llm
from src.services.minutes_field_resolver import (
    KHOA_CHINH_TAC_THEO_VAI,
    chuan_hoa_field_key,
    la_truong_danh_sach,
    vai_cua_field_key,
    vai_goi_y_hop_le,
)
from src.services.minutes_section_scanner import MinutesSectionScanner, MucNhanDien
from src.services.templateparser_contract import chuan_hoa_person_role, kiem_tra_du_doan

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

_SUY_TEN_PROMPT = """Bạn xem các VỊ TRÍ NGHI LÀ placeholder trong mẫu .docx và quyết định
vị trí nào thực sự là ô cần người dùng điền. Python đã tìm vị trí; bạn CHỈ phân loại và đặt
tên, không được thêm vị trí mới.

Với mỗi mục:
- `index`: chép đúng index đã cho.
- `is_placeholder`: trả false nếu đây không phải ô cần điền. Bạn ĐƯỢC PHÉP và được khuyến
  khích từ chối khi ngữ cảnh không đủ rõ.
- `field_key`: nếu true, đặt snake_case ASCII không dấu, ví dụ `ho_va_ten`.
- `label`: nhãn tiếng Việt ngắn gọn.
- `field_type`: một trong text | date | currency | number.
- `vai_goi_y`: chọn đúng một vai trong tập đóng: `tieu_de`, `ngay_hop`, `thoi_luong`,
  `nguoi_tham_du`, `quyet_dinh`, `ket_luan`, `viec_can_lam`, `van_de_ton_dong`,
  `noi_dung_thao_luan`, `muc_dich`; nếu không chắc thì để chuỗi rỗng. Không tự tạo vai mới.
  Phân biệt `quyet_dinh` với `ket_luan`: `quyet_dinh` chỉ dùng cho mục liệt kê những điều đã
  được CHỐT ("Các quyết định", "Nghị quyết"); mục "Kết luận cuộc họp" dùng `ket_luan`.

Ví dụ âm tính bắt buộc:
1. `và các nội dung khác …………` là dấu chấm lửng trong câu văn -> is_placeholder=false.
2. `[Ghi chú]` dùng làm tiêu đề mục, không phải chỗ điền -> is_placeholder=false.
3. Nếu `raw` chỉ có dấu chấm mà cả `context_truoc` và `context_dong_truoc` đều không cho
   biết ô đó dùng để điền gì -> is_placeholder=false; tuyệt đối không đoán tên.

Quy tắc cho các dạng Word thường gặp:
- Nhãn không nhất thiết có dấu `:`. Với `CÔNG TY …………`, cụm chữ hoa ngay trước ô là nhãn.
- Nếu ô chỉ có dấu chấm và nhãn nằm ở paragraph trước, dùng `context_dong_truoc` làm nhãn;
  ví dụ `Quyết định:` ở dòng trước -> field_key `quyet_dinh`.
- Một câu có nhiều ô thì phân loại từng index riêng. `hồi …… ngày …… tháng …… năm ……` là
  bốn ô `gio`, `ngay`, `thang`, `nam`, không được gộp thành một field.

Phải dùng cả ngữ cảnh trước, sau và dòng trước; không suy đoán chỉ từ chuỗi `_____`.

Các vị trí nghi ngờ:
{danh_sach}
"""


class TruongDuDoan(BaseModel):
    field_key: str = Field(description="Chép nguyên văn tên biến gốc, không đổi")
    label: str = Field(description="Nhãn tiếng Việt ngắn gọn, dễ đọc")
    field_type: Literal["text", "date", "currency", "number"] = Field(
        description="Kiểu dữ liệu đoán theo ý nghĩa tên biến"
    )


class DanhSachTruongDuDoan(BaseModel):
    fields: list[TruongDuDoan]


class TruongSuyDoan(BaseModel):
    index: int
    is_placeholder: bool
    field_key: str = ""
    label: str = ""
    field_type: Literal["text", "date", "currency", "number"] = "text"
    vai_goi_y: str = ""
    # Hai trường dưới do PIPELINE gắn sau khi kiểm hợp đồng, KHÔNG phải LLM sinh ra. Chúng
    # nằm ngoài schema structured-output (`exclude=True`) để không lọt vào prompt.
    ly_do_hong: str = Field(default="", exclude=True)
    raw_output: str = Field(default="", exclude=True)


class DanhSachTruongSuyDoan(BaseModel):
    fields: list[TruongSuyDoan]


@dataclass(frozen=True)
class TemplateComparison:
    source_file: str
    active_backend: str
    summary: dict[str, int]
    candidates: list[dict[str, Any]]


class ParsedField:
    """Kết quả 1 biến đã parse — value object trả cho `ContractTemplateService` ghi DB."""

    __slots__ = (
        "field_key",
        "label",
        "field_type",
        "order_index",
        "detected_by",
        "vai_goi_y",
        "hit_index",
        "vi_tri",
    )

    def __init__(
        self,
        *,
        field_key: str,
        label: str,
        field_type: str,
        order_index: int,
        detected_by: Literal["jinja", "heuristic"],
        vai_goi_y: str | None = None,
        hit_index: int | None = None,
        vi_tri: PlaceholderPosition | None = None,
    ) -> None:
        self.field_key = field_key
        self.label = label
        self.field_type = field_type
        self.order_index = order_index
        self.detected_by = detected_by
        self.vai_goi_y = vai_goi_y
        # Chỉ có ở nhánh heuristic: vị trí thứ mấy trong `PlaceholderScanner.quet`.
        # KHÔNG ghi xuống DB — chỉ dùng ngay lúc parse để dựng bản Jinja
        # (`template_jinja_converter`), vì nếu không có nó thì giá trị điền được sẽ không
        # có đường nào ghi ngược vào file `.docx`.
        self.hit_index = hit_index
        # Chỉ có ở nhánh quét-mục (`MinutesSectionScanner`): vị trí ghi TRỰC TIẾP. Nhánh đó
        # không đi tìm dấu chấm nên không có `hit_index` nào để tham chiếu. Cũng KHÔNG ghi
        # xuống DB, cùng lý do như `hit_index`.
        self.vi_tri = vi_tri


class TemplateFieldParser:
    """Liệt kê biến Jinja2 trong mẫu `.docx` + nhờ LLM đặt nhãn dễ đọc.

    Không giữ state giữa các lần gọi — tạo mới mỗi lần dùng, giống quy ước
    `FactReviewService`/`VoiceprintMatcher`.
    """

    def __init__(self) -> None:
        self.last_comparison: TemplateComparison | None = None

    async def phan_tich(self, docx_bytes: bytes) -> list[ParsedField]:
        """Điểm vào chính — gọi từ `parse_template_job` (RQ).

        Trả `[]` nếu mẫu không có biến Jinja2 nào (không phải lỗi — mẫu có thể chỉ là văn
        bản tĩnh, người dùng chưa thêm placeholder). Ném lỗi nếu file không mở được như
        `.docx` hợp lệ — đó MỚI là lỗi thật, `ContractTemplateService` bắt và đặt
        `status=failed`.
        """
        bien_tho = self._lay_bien_jinja(docx_bytes)
        if bien_tho:
            return await self._doan_nhan_va_kieu(bien_tho)

        # Nhánh quét-mục đứng TRƯỚC nhánh heuristic và KHÔNG khoá sau cờ cấu hình: nó tất định
        # (khớp nhãn tiếng Việt với bộ từ khoá `_VAI_THEO_KEY`), không gọi LLM nên không có
        # khả năng bịa — thứ mà `enable_heuristic_template_parse` sinh ra để đề phòng.
        # Mẫu biên bản đời thật không có biến Jinja nào; trước nhánh này chúng rơi thẳng xuống
        # `return []`, tức người dùng upload mẫu rồi thấy "0 trường".
        muc = MinutesSectionScanner().quet(docx_bytes)
        if muc:
            return self._tu_muc_nhan_dien(muc)

        if not get_settings().enable_heuristic_template_parse:
            return []
        scanner_started = time.perf_counter()
        hits = PlaceholderScanner().quet(docx_bytes)
        logger.info(
            "[TP] scanner_done candidates=%s elapsed_ms=%.1f",
            len(hits),
            (time.perf_counter() - scanner_started) * 1000,
        )
        return await self._classify_hits(hits)

    async def phan_tich_compare(
        self, docx_bytes: bytes, *, source_file: str = ""
    ) -> tuple[list[ParsedField], TemplateComparison | None]:
        """Diagnostic entrypoint; scanner runs exactly once and Fill is never invoked."""
        fields = await self.phan_tich(docx_bytes)
        if self.last_comparison is not None and source_file:
            self.last_comparison = TemplateComparison(
                source_file=source_file,
                active_backend=self.last_comparison.active_backend,
                summary=self.last_comparison.summary,
                candidates=self.last_comparison.candidates,
            )
        return fields, self.last_comparison

    async def _classify_hits(self, hits: list[PlaceholderHit]) -> list[ParsedField]:
        settings = get_settings()
        if not hits:
            return []
        if getattr(settings, "template_parser_compare", False):
            return await self._compare_hits(hits)
        if getattr(settings, "template_parser_backend", "deepseek") == "qwen_v5":
            try:
                return await self._qwen_voi_cuu_tung_hang(hits)
            except Exception as exc:
                # Chỉ tới đây khi CẢ LƯỢT GỌI Qwen hỏng (Modal sập, hết giờ chờ, app chưa
                # deploy) — không phải khi vài hàng lẻ không hợp lệ; những hàng đó đã được
                # `_qwen_voi_cuu_tung_hang` xử lý riêng.
                if not getattr(settings, "template_parser_fallback_deepseek", True):
                    raise
                logger.warning("TemplateParser Qwen V5 lỗi cả lượt (%s) — DeepSeek cả lô", exc)
        return await self._suy_ten_tu_hit(hits)

    async def _qwen_voi_cuu_tung_hang(self, hits: list[PlaceholderHit]) -> list[ParsedField]:
        """Qwen là model CHÍNH. DeepSeek chỉ chạy cho hàng Qwen trả về không dùng được.

        Hàng Qwen hợp lệ KHÔNG bao giờ bị gọi lại DeepSeek, và DeepSeek KHÔNG được phép ghi
        đè lên hàng Qwen hợp lệ — kể cả khi nó có thể đúng hơn. Đây là đường cứu hộ, không
        phải trọng tài.
        """
        settings = get_settings()
        du_doan = await self._qwen_predictions(hits)
        cho_phep_cuu = bool(getattr(settings, "template_parser_fallback_deepseek", True))

        hong: list[int] = []          # index trong `hits` của hàng Qwen không dùng được
        cuu_duoc: dict[int, TruongSuyDoan] = {}
        for item in du_doan:
            if item.ly_do_hong:
                hong.append(item.index)

        for index in hong:
            if not cho_phep_cuu:
                break
            thay = await self._cuu_mot_hang_bang_deepseek(hits, index)
            if thay is not None:
                cuu_duoc[index] = thay

        khong_cuu_duoc = [i for i in hong if i not in cuu_duoc]
        cuoi_cung = [cuu_duoc.get(item.index, item) for item in du_doan]
        # Hàng vẫn hỏng thì KHÔNG được lọt xuống như một field bình thường.
        cuoi_cung = [x for x in cuoi_cung if not (x.ly_do_hong and x.index in khong_cuu_duoc)]

        logger.info(
            "[TP] batch total=%s qwen_valid=%s qwen_invalid=%s deepseek_attempted=%s "
            "deepseek_recovered=%s unrecovered=%s fallback_rate=%.4f",
            len(hits),
            len(hits) - len(hong),
            len(hong),
            len(hong) if cho_phep_cuu else 0,
            len(cuu_duoc),
            len(khong_cuu_duoc),
            (len(hong) / len(hits)) if hits else 0.0,
        )
        for index in khong_cuu_duoc:
            item = next((x for x in du_doan if x.index == index), None)
            logger.warning(
                "[TP] row_unrecovered index=%s reason=%s source=qwen_v5 out=%.200s",
                index,
                item.ly_do_hong if item else "?",
                (item.raw_output if item else "") or "",
            )
        return self._doi_chieu_voi_hit(hits, cuoi_cung)

    async def _cuu_mot_hang_bang_deepseek(
        self, hits: list[PlaceholderHit], index: int
    ) -> TruongSuyDoan | None:
        """Gọi DeepSeek cho ĐÚNG MỘT hàng. Trả None nếu DeepSeek cũng không cứu được."""
        try:
            thay = await self._suy_ten_tho(
                [hits[index]], ten="TemplatePlaceholderNamerFallback"
            )
        except Exception as exc:
            logger.warning("[TP] deepseek_failed index=%s err=%s", index, exc)
            return None
        for item in thay:
            if item.index != 0:
                continue
            item = item.model_copy(update={"index": index})
            ly_do = kiem_tra_du_doan(item)
            if not ly_do:
                logger.warning(
                    "[TP] deepseek_invalid index=%s reason=%s", index, ly_do.ly_do
                )
                return None
            logger.info("[TP] row_recovered index=%s source=deepseek", index)
            return item
        logger.warning("[TP] deepseek_empty index=%s", index)
        return None

    async def _qwen_predictions(self, hits: list[PlaceholderHit]) -> list[TruongSuyDoan]:
        from src.services.modal_templateparser_v5 import TemplateCandidate, predict_candidates

        candidates = [
            TemplateCandidate(
                raw=h.raw,
                context_before=h.context_truoc,
                previous_line=h.context_dong_truoc,
                context_after=h.context_sau,
            )
            for h in hits
        ]
        qwen_started = time.perf_counter()
        logger.info("[TP] qwen_request_start candidates=%s", len(candidates))
        predictions = await predict_candidates(candidates)
        logger.info(
            "[TP] qwen_request_done candidates=%s elapsed_s=%.3f",
            len(candidates),
            time.perf_counter() - qwen_started,
        )
        ket_qua: list[TruongSuyDoan] = []
        for i, p in enumerate(predictions):
            ly_do = kiem_tra_du_doan(p)
            vai = vai_cua_field_key(p.field_key or "") if p.is_placeholder else None
            if not p.is_placeholder or ly_do:
                # Hàng bị từ chối / hàng hỏng thì `field_type` của model có thể là bất cứ
                # thứ gì; ép về giá trị mặc định hợp lệ để pydantic không chết ở đây thay
                # vì chết đúng chỗ đã kiểm.
                kieu = "text"
            else:
                kieu = p.field_type or "text"
            if (p.person_role or "") and chuan_hoa_person_role(p.person_role) == "UNKNOWN":
                logger.warning(
                    "[TP] person_role_out_of_contract index=%s value=%r", i, p.person_role
                )
            ket_qua.append(
                TruongSuyDoan(
                    index=i,
                    is_placeholder=p.is_placeholder,
                    field_key=p.field_key or "",
                    # field_key vẫn là hợp đồng máy; Qwen cấp nhãn tiếng Việt để hiển thị.
                    label=(p.label or p.field_key or ""),
                    field_type=kieu,
                    # KHÔNG dùng `semantic_group` ở đây. `semantic_group` là NHÓM PHÂN LOẠI
                    # của registry (`person_information`, `temporal_information`), còn
                    # `vai_goi_y` cần một VAI trong `VAI_HOP_LE` (`chu_tri`, `ngay_hop`).
                    # Hai tập giao nhau bằng RỖNG — gán chéo là đường fallback chết từ trong
                    # thiết kế. Vai suy tất định từ field_key, không có thì để rỗng.
                    vai_goi_y=vai.value if vai is not None else "",
                    ly_do_hong=ly_do.ly_do,
                    raw_output=(p.raw_output or "") if ly_do else "",
                )
            )
        return ket_qua

    async def _compare_hits(self, hits: list[PlaceholderHit]) -> list[ParsedField]:
        import asyncio

        settings = get_settings()
        deep_task, qwen_task = await asyncio.gather(
            self._suy_ten_tu_hit(hits), self._qwen_predictions(hits), return_exceptions=True
        )
        deep_fields = [] if isinstance(deep_task, BaseException) else deep_task
        qwen_raw = [] if isinstance(qwen_task, BaseException) else qwen_task
        qwen_fields = self._doi_chieu_voi_hit(hits, qwen_raw)
        deep_by = {f.hit_index: f for f in deep_fields}
        qwen_by = {f.hit_index: f for f in qwen_fields}
        rows: list[dict[str, Any]] = []
        summary = {
            "scanner_candidates": len(hits),
            "same_decision": 0,
            "different_is_placeholder": 0,
            "different_field_key": 0,
            "different_role": 0,
        }
        for i, hit in enumerate(hits):
            d, q = deep_by.get(i), qwen_by.get(i)
            decision_diff = (d is None) != (q is None)
            key_diff = bool(d and q and d.field_key != q.field_key)
            summary["different_is_placeholder" if decision_diff else "same_decision"] += 1
            summary["different_field_key"] += int(key_diff)
            rows.append(
                {
                    "candidate_index": i,
                    "input": {
                        "raw": hit.raw,
                        "context_before": hit.context_truoc,
                        "previous_line": hit.context_dong_truoc,
                        "context_after": hit.context_sau,
                    },
                    "deepseek": self._field_dict(d),
                    "qwen_v5": self._field_dict(q),
                    "diff": {
                        "is_placeholder_changed": decision_diff,
                        "field_key_changed": key_diff,
                        "role_changed": False,
                    },
                }
            )
        self.last_comparison = TemplateComparison("", settings.template_parser_backend, summary, rows)
        self._log_comparison(self.last_comparison)
        active = qwen_fields if settings.template_parser_backend == "qwen_v5" else deep_fields
        if settings.template_parser_backend == "qwen_v5" and isinstance(qwen_task, BaseException):
            if settings.template_parser_fallback_deepseek:
                return deep_fields
            raise qwen_task
        return active

    @staticmethod
    def _field_dict(field: ParsedField | None) -> dict[str, Any]:
        if field is None:
            return {"is_placeholder": False}
        return {
            "is_placeholder": True,
            "field_key": field.field_key,
            "label": field.label,
            "field_type": field.field_type,
            "person_role": field.vai_goi_y or "",
        }

    @staticmethod
    def _log_comparison(report: TemplateComparison) -> None:
        logger.info("=" * 72)
        logger.info(
            "TemplateParser compare | active=%s | summary=%s",
            report.active_backend,
            report.summary,
        )
        for row in report.candidates:
            inp = row["input"]
            differences = [key for key, changed in row["diff"].items() if changed]
            logger.info("TemplateParser compare | Candidate #%s", row["candidate_index"])
            logger.info("  previous_line : %r", inp["previous_line"])
            logger.info("  context_before: %r", inp["context_before"])
            logger.info("  raw           : %r", inp["raw"])
            logger.info("  context_after : %r", inp["context_after"])
            logger.info("  DeepSeek      : %s", row["deepseek"])
            logger.info(
                "  Qwen V5%s: %s",
                " <-- ACTIVE" if report.active_backend == "qwen_v5" else "",
                row["qwen_v5"],
            )
            logger.info("  DIFF          : %s", differences or ["NONE"])
            logger.info("-" * 72)

    def _tu_muc_nhan_dien(self, muc: list[MucNhanDien]) -> list[ParsedField]:
        """Mục đã nhận ra -> `ParsedField`, không qua LLM.

        `field_key` dùng khoá CHÍNH TẮC của vai (`ds_quyet_dinh`, `noi_dung_thao_luan`...) chứ
        không phải nhãn trong mẫu: khoá chính tắc ổn định giữa hai lần parse và khớp thẳng
        `_VAI_THEO_KEY`, nên `MinutesFieldResolver` nhận ra ngay mà không cần `vai_goi_y`.
        `vai_goi_y` vẫn được ghi để `vai_cua_template_field` còn đường lùi nếu bộ alias đổi.

        `detected_by="heuristic"` (không phải một giá trị mới): cột có CHECK constraint
        `IN ('jinja','heuristic')`, và `_luu_ban_jinja` lọc theo đúng giá trị này để dựng bản
        Jinja. Thêm giá trị thứ ba đòi một migration mà không đổi được hành vi nào.
        """
        ket_qua: list[ParsedField] = []
        for i, m in enumerate(muc):
            # `vai is None` -> mục NHẬN RA được nhưng hệ thống không có dữ liệu cho nó
            # (`_NHAN_NHAP_TAY`: "Giữ chức vụ", "Tại ..."). Vẫn phải tạo trường, nếu không màn
            # HITL #2 không có ô nào để người dùng gõ và mục đó vĩnh viễn trống.
            field_key = KHOA_CHINH_TAC_THEO_VAI[m.vai] if m.vai is not None else m.khoa
            if not field_key:
                continue
            ket_qua.append(
                ParsedField(
                    field_key=field_key,
                    label=m.nhan,
                    field_type="list" if la_truong_danh_sach(field_key) else "text",
                    order_index=i,
                    detected_by="heuristic",
                    vai_goi_y=m.vai.value if m.vai is not None else None,
                    vi_tri=m.vi_tri,
                )
            )
        return ket_qua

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
            ket_qua: DanhSachTruongDuDoan = await ainvoke_ket_qua(llm, prompt, ten="TemplateFieldParser")
        except Exception as exc:
            logger.warning(
                "TemplateFieldParser: LLM đặt nhãn thất bại (%s) — dùng field_key thô làm nhãn",
                exc,
            )
            return self._ket_qua_du_phong(danh_sach_thu_tu)

        return self._doi_chieu_voi_bien_that(danh_sach_thu_tu, ket_qua.fields)

    def _doi_chieu_voi_bien_that(self, danh_sach_thu_tu: list[str], du_doan: list[TruongDuDoan]) -> list[ParsedField]:
        """Chỉ tin field_key nào THẬT SỰ có trong mẫu — bỏ biến LLM tự bịa thêm, và bù nhãn
        thô cho biến LLM bỏ sót (KHÔNG được mất 1 biến thật nào, dù LLM có làm tốt hay không).
        """
        nhan_theo_key = {d.field_key: d for d in du_doan if d.field_key in danh_sach_thu_tu}
        return [
            ParsedField(
                field_key=key,
                label=nhan_theo_key[key].label if key in nhan_theo_key else key,
                field_type=self._quyet_dinh_field_type(key, nhan_theo_key.get(key)),
                order_index=i,
                detected_by="jinja",
            )
            for i, key in enumerate(danh_sach_thu_tu)
        ]

    def _quyet_dinh_field_type(self, field_key: str, du_doan: TruongDuDoan | TruongSuyDoan | None) -> str:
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
                detected_by="jinja",
            )
            for i, key in enumerate(danh_sach_thu_tu)
        ]

    async def _suy_ten_tho(
        self, hits: list[PlaceholderHit], *, ten: str = "TemplatePlaceholderNamer"
    ) -> list[TruongSuyDoan]:
        """Một lượt DeepSeek trên đúng danh sách hit đưa vào, trả dự đoán THÔ.

        Index trong kết quả đánh theo VỊ TRÍ TRONG `hits` truyền vào, không phải vị trí
        trong lô gốc — nên khi cứu một hàng lẻ thì phía gọi phải đánh số lại.
        """
        if not hits:
            return []
        danh_sach = "\n".join(
            (
                f"[{index}] raw={hit.raw!r}; goi_y={hit.goi_y!r}; "
                f"context_truoc={hit.context_truoc!r}; "
                f"context_dong_truoc={hit.context_dong_truoc!r}; "
                f"context_sau={hit.context_sau!r}"
            )
            for index, hit in enumerate(hits)
        )
        llm = get_structured_llm(DanhSachTruongSuyDoan, temperature=0.0)
        ket_qua: DanhSachTruongSuyDoan = await ainvoke_ket_qua(
            llm, _SUY_TEN_PROMPT.format(danh_sach=danh_sach), ten=ten
        )
        return ket_qua.fields

    async def _suy_ten_tu_hit(self, hits: list[PlaceholderHit]) -> list[ParsedField]:
        """Nhờ LLM phân loại/đặt tên hit; lỗi hoặc từ chối thì không tạo field rác."""
        if not hits:
            return []
        try:
            du_doan = await self._suy_ten_tho(hits)
        except Exception as exc:
            logger.warning(
                "TemplateFieldParser: LLM đặt tên placeholder thất bại (%s) — bỏ nhánh heuristic",
                exc,
            )
            return []
        return self._doi_chieu_voi_hit(hits, du_doan)

    def _doi_chieu_voi_hit(
        self,
        hits: list[PlaceholderHit],
        du_doan: list[TruongSuyDoan],
    ) -> list[ParsedField]:
        """Chỉ giữ index thật được xác nhận, chuẩn hóa và khử trùng field key."""
        theo_index: dict[int, TruongSuyDoan] = {}
        for item in du_doan:
            if item.is_placeholder and 0 <= item.index < len(hits) and item.index not in theo_index:
                theo_index[item.index] = item

        used_keys: set[str] = set()
        result: list[ParsedField] = []
        for index in sorted(theo_index):
            item = theo_index[index]
            base_key = chuan_hoa_field_key(item.field_key)
            if not base_key:
                continue
            field_key = base_key
            suffix = 2
            while field_key in used_keys:
                field_key = f"{base_key}_{suffix}"
                suffix += 1
            used_keys.add(field_key)
            result.append(
                ParsedField(
                    field_key=field_key,
                    label=item.label.strip() or field_key,
                    field_type=self._quyet_dinh_field_type(field_key, item),
                    order_index=len(result),
                    detected_by="heuristic",
                    vai_goi_y=vai_goi_y_hop_le(item.vai_goi_y),
                    hit_index=index,
                )
            )
        return result
