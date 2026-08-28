"""Field Mapper — điền giá trị cho các trường của 1 mẫu hợp đồng, dựa trên `facts` đã trích
từ 1 audio_job. Xem docs/planning/contract_autofill_plan.md §5.3.

QUYẾT ĐỊNH KIẾN TRÚC: một lệnh gọi LLM TUYẾN TÍNH, KHÔNG chạy trong LangGraph — khác hẳn
`meeting_graph.py` (thật sự cần chạy song song Curator→Analyst∥FactExtractor→Critic). Gọi
thẳng từ RQ job (`contract_fill_service.fill_document_job`), không ép vào graph chỉ để giống.

RÀNG BUỘC BẮT BUỘC (từ doc 18 §5.2): trường nào không có bằng chứng trong evidence thì để
trống, KHÔNG suy diễn. `_kiem_tra_verbatim()` là Python THUẦN, chạy SAU LLM, đúng triết lý
`PIPELINE.md` §0 ("verification là Python thuần, chạy sau LLM") — LLM được tin cho việc "tìm
ứng viên", KHÔNG được tin cho việc "ứng viên đó có thật hay không".

=== V2: TÁCH `raw_quote` KHỎI `normalized_value` (sửa lỗi "mọi trường đều trống") ===

Bản V1 bắt LLM trả đúng MỘT chuỗi rồi so `in` (substring tuyệt đối) chuỗi đó với transcript.
Lỗi: LLM tự nhiên chuẩn hoá dữ liệu khi điền hợp đồng — nghe "hai mươi tháng tám" nhưng điền
"20/08"; nghe "hai trăm triệu" nhưng điền "200.000.000 đồng". Giá trị đã chuẩn hoá gần như
KHÔNG BAO GIỜ là substring của transcript, nên `_kiem_tra_verbatim` loại sạch ứng viên hợp lệ
và mọi trường về `None`/0% — đúng triệu chứng đo được khi chạy thật.

V2 tách làm hai vai:
  * `raw_quote`        — cụm từ CHÉP NGUYÊN VĂN từ evidence, dùng để ĐỐI CHIẾU (verify).
  * `normalized_value` — giá trị đã định dạng, dùng để ĐIỀN vào hợp đồng (không verify).
Chỉ `raw_quote` bị đối chiếu; qua được thì `normalized_value` mới được nhận. Nhờ vậy vẫn giữ
nguyên tính chất chống bịa (phải có bằng chứng thật) mà không phạt LLM vì đã định dạng đúng
việc của nó.

Đối chiếu cũng được NỚI từ `in` tuyệt đối sang: (1) bỏ dấu câu + hạ chữ thường, rồi (2) nếu
vẫn trượt thì trượt cửa sổ theo từ và chấm bằng `difflib.SequenceMatcher`, đạt >= ngưỡng
(mặc định 0.8) là qua. Lý do: ASR/Curator lệch vài ký tự là chuyện thường trong chính eval của
dự án ("Cloudflare R2" -> "clau air hai") — so tuyệt đối biến sai số nhỏ thành mất trắng dữ liệu.

CẢNH BÁO CÓ CHỦ ĐÍCH — kho đối chiếu gồm CẢ `facts`, không chỉ transcript: prompt chỉ đưa
`facts` cho LLM đọc (transcript đầy đủ có thể rất dài, xem §5.3), nên LLM chỉ có thể chép
`raw_quote` từ fact chứ không thể chép từ transcript nó chưa từng thấy. Đối chiếu riêng với
transcript vì thế sẽ trượt một cách hệ thống. Hệ quả: bảo đảm còn lại là "giá trị phải có
trong evidence đã được trích + Critic duyệt", YẾU HƠN "phải có nguyên văn trong transcript" —
nhưng vẫn chặn đúng lớp lỗi nguy hiểm nhất (LLM bịa ra mã số thuế/tên công ty từ hư không).
Muốn khôi phục bảo đảm mạnh, phải đưa transcript vào prompt — việc riêng, xem ghi chú cuối file.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from enum import StrEnum

from pydantic import BaseModel, Field

from src.agents.date_grounding import bo_dau
from src.core.logging import get_logger
from src.db.models import Fact, TemplateField, TranscriptSegment
from src.services.llm import ainvoke_ket_qua, get_structured_llm

logger = get_logger(__name__)


class EvidenceStrength(StrEnum):
    """Mức liên kết giữa quote và nguồn thật; chỉ tồn tại trong RAM."""

    EXACT_SOURCE = "exact_source"
    TRANSCRIPT_MATCH = "transcript_match"
    OTHER_FACT_MATCH = "other_fact_match"
    NONE = "none"


class ReasonCode(StrEnum):
    """Lý do quyết định fill, dùng cho test và log; không persist vào DB."""

    EXACT_SOURCE_MATCH = "EXACT_SOURCE_MATCH"
    TRANSCRIPT_MATCH = "TRANSCRIPT_MATCH"
    OTHER_FACT_MATCH = "OTHER_FACT_MATCH"
    NO_EVIDENCE = "NO_EVIDENCE"
    NO_SOURCE_AVAILABLE = "NO_SOURCE_AVAILABLE"
    SYNTHESIZED_VALUE = "SYNTHESIZED_VALUE"
    VALUE_SHAPE_MISMATCH = "VALUE_SHAPE_MISMATCH"
    SENSITIVE_FIELD_SEMANTIC_MISMATCH = "SENSITIVE_FIELD_SEMANTIC_MISMATCH"
    ROLE_REQUIRES_EXPLICIT_EVIDENCE = "ROLE_REQUIRES_EXPLICIT_EVIDENCE"
    LLM_FAILED = "LLM_FAILED"
    DETERMINISTIC_SOURCE = "DETERMINISTIC_SOURCE"
    AI_GENERATED_VALUE = "AI_GENERATED_VALUE"
    UNRESOLVED_IDENTITY = "UNRESOLVED_IDENTITY"


TRUONG_NHAY_CAM: frozenset[str] = frozenset(
    {
        "ngay_cap",
        "thang_cap",
        "nam_cap",
        "ngay_ky",
        "ngay_hieu_luc",
        "ma_so_thue",
        "so_giay_phep",
        "so_cmnd",
        "so_can_cuoc",
        "so_tai_khoan",
        "dia_chi",
        "so_phieu_tan_thanh",
        "so_phieu_khong_tan_thanh",
        "so_phieu_trang",
    }
)

NEO_TU_VUNG: dict[str, tuple[str, ...]] = {
    "ngay_cap": ("ban hanh",),
    "thang_cap": ("ban hanh",),
    "nam_cap": ("ban hanh",),
    "ngay_ky": ("ky ket",),
    "ngay_hieu_luc": ("hieu luc",),
    "ma_so_thue": ("ma so thue", "mst"),
    "so_giay_phep": ("giay phep", "so giay phep"),
    "so_cmnd": ("cmnd", "chung minh nhan dan"),
    "so_can_cuoc": ("can cuoc", "cccd"),
    "so_tai_khoan": ("tai khoan", "stk"),
    "dia_chi": ("dia chi", "tru so"),
    "so_phieu_tan_thanh": ("phieu tan thanh", "tan thanh"),
    "so_phieu_khong_tan_thanh": ("phieu khong tan thanh", "khong tan thanh"),
    "so_phieu_trang": ("phieu trang",),
}

# Các neo này mất nghĩa nếu bỏ dấu (`cấp`/`cập`, `ký`/`kỳ`), nên phải khớp trên văn bản gốc.
NEO_TU_VUNG_CO_DAU: dict[str, tuple[str, ...]] = {
    "ngay_cap": ("cấp ngày", "ngày cấp"),
    "thang_cap": ("cấp ngày", "ngày cấp"),
    "nam_cap": ("cấp ngày", "ngày cấp"),
    "ngay_ky": ("ký ngày", "ngày ký", "ký kết"),
}

TRUONG_SO_PHIEU: frozenset[str] = frozenset(
    {"so_phieu_tan_thanh", "so_phieu_khong_tan_thanh", "so_phieu_trang"}
)

# Trường mà hệ thống KHÔNG có nguồn dữ liệu nào -> để trống cho người dùng nhập, tuyệt đối
# không đưa cho LLM đoán.
#
# `y_kien_*` VẪN nằm đây dù `MinutesFieldResolver._y_kien_phat_bieu` (2026-08-26) đã dựng được
# mục ý kiến tất định qua `Citation`. Hai chuyện khác nhau và không mâu thuẫn:
#   * đường BIÊN BẢN đi qua alias `_VAI_THEO_KEY`, mà `vai_cua_template_field` khớp alias TRƯỚC
#     khi ngó tới tập này -> vẫn nhận vai mới bình thường;
#   * đường còn lại (hợp đồng, hoặc biên bản không nạp được trích dẫn) rơi xuống `FieldMapper`,
#     và ở đó LLM sẽ nhét một câu tóm tắt CHUNG vào ô "ý kiến của từng người" — đúng ca hồi quy
#     `test_tom_tat_chung_khong_duoc_dien_y_kien_ca_nhan`. Gỡ khỏi đây là mở lại lỗ đó.
#
# `thanh_vien_vang_mat`: hệ thống chỉ biết ai CÓ nói trong audio, suy ra người vắng mặt là bịa.
KHONG_CO_NGUON: frozenset[str] = frozenset(
    {
        "thanh_vien_vang_mat",
        "cac_thanh_vien_vang_mat",
        "danh_sach_vang_mat",
        "thanh_vien_khong_du",
        # Nhóm dưới đây do `MinutesSectionScanner._NHAN_NHAP_TAY` sinh ra: mục CÓ chỗ điền
        # nhưng cuộc họp không phải nguồn của nó (chức vụ, địa điểm, số văn bản...). Người dùng
        # gõ ở HITL #2; để LLM đoán thì nó bịa ra một cái tên/địa chỉ nghe rất thật.
        "chuc_vu",
        "dia_diem",
        "ten_to_chuc",
        "so_van_ban",
        "ve_viec",
        "chu_tri",
        "thu_ky",
        "y_kien_phat_bieu",
        "y_kien_tung_thanh_vien",
        "y_kien_cua_tung_thanh_vien",
        "phat_bieu_cua",
    }
)

TRUONG_HINH_DANG: frozenset[str] = frozenset({"gio", "phut", "ngay", "thang", "nam"})

# Tỉ lệ giống nhau tối thiểu giữa `raw_quote` và một cửa sổ trong evidence để coi là "có thật".
# 0.8 = cho lệch ~1/5 ký tự, đủ nuốt sai số ASR và khác biệt dấu câu.
#
# CHỈ MÌNH NGƯỠNG NÀY LÀ KHÔNG ĐỦ AN TOÀN, và đây là chỗ dễ sai nhất của cả file: khoảng cách
# ký tự KHÔNG phân biệt được chỗ sai vô hại với chỗ sai chết người. "500 triệu đồng" vs
# "200 triệu đồng" chỉ khác 2/14 ký tự -> giống tới ~0.93, thừa sức vượt 0.8, tức là hệ thống
# sẽ điền SAI SỐ TIỀN vào hợp đồng mà vẫn tự tin. Đo được bằng test
# `test_verbatim_khong_khop_thi_false`. Vì vậy phần chữ được so mờ, còn phần SỐ bị so TUYỆT
# ĐỐI riêng — xem `_so_deu_co_mat`.
_NGUONG_GIONG_NHAU = 0.8

# Dưới độ dài này thì CHỈ chấp nhận khớp tuyệt đối, không dùng SequenceMatcher: với chuỗi quá
# ngắn tỉ lệ mất hết ý nghĩa ("Bên A" vs "Bên B" giống tới 0.8 — sẽ nhận nhầm bên ký hợp đồng).
_DO_DAI_TOI_THIEU_DE_NOI_LONG = 8

_MAP_PROMPT = """Bạn điền giá trị cho các trường của một mẫu hợp đồng/biên bản, CHỈ dựa trên
danh sách sự kiện (facts) đã trích từ một cuộc họp thật — KHÔNG được bịa, KHÔNG được suy diễn
giá trị không xuất hiện trong facts dưới đây.

Với MỖI ứng viên bạn phải trả ĐỦ HAI chuỗi, phục vụ hai mục đích KHÁC NHAU:

1. `raw_quote` — CHÉP NGUYÊN VĂN cụm từ trong fact, KHÔNG sửa một ký tự nào: không đổi số,
   không đổi định dạng ngày, không bỏ/thêm chữ, không viết tắt. Chuỗi này CHỈ dùng để hệ thống
   đối chiếu ngược lại evidence, KHÔNG hiển thị cho người dùng. Chép sai = ứng viên bị loại.
2. `normalized_value` — giá trị ĐÃ ĐỊNH DẠNG để điền thẳng vào hợp đồng (ngày dạng dd/mm/yyyy,
   tiền dạng số, bỏ các từ đệm). Đây mới là thứ hiển thị trong văn bản cuối.

Ví dụ (fact ghi: "Hạn bàn giao là ngày hai mươi tháng tám"):
   raw_quote = "ngày hai mươi tháng tám"   <- chép y nguyên
   normalized_value = "20/08"              <- định dạng lại

Ví dụ (fact ghi: "Ngân sách marketing quý này là 200 triệu đồng"):
   raw_quote = "200 triệu đồng"
   normalized_value = "200.000.000 đồng"

Nếu giá trị vốn đã đúng định dạng thì hai chuỗi được phép GIỐNG HỆT nhau — vẫn phải trả cả hai.

QUY TẮC BẮT BUỘC:
- Trả tối đa 5 ứng viên mỗi trường, sắp giảm dần theo `plausibility` (0..1, do BẠN tự chấm —
  đây là ước lượng chủ quan, KHÔNG phải phép đo toán học).
- `fact_ref`: mã fact bạn lấy giá trị đó ra (vd "FACT_3") — BẮT BUỘC nếu có ứng viên, để trống
  chuỗi nếu bạn không chắc fact nào.
- KHÔNG tìm thấy gì phù hợp cho 1 trường -> để `candidates` RỖNG cho trường đó. RỖNG là kết
  quả BÌNH THƯỜNG, không phải lỗi — cuộc họp không phải lúc nào cũng nói hết mọi trường của
  một mẫu hợp đồng (vd mã số thuế, người đại diện pháp luật... hiếm khi được nhắc tới).

Các trường cần điền:
{danh_sach_truong}

Facts đã trích từ cuộc họp:
{danh_sach_fact}
"""


class UngVienTruong(BaseModel):
    raw_quote: str = Field(
        description="Cụm từ CHÉP NGUYÊN VĂN từ fact — chỉ dùng để đối chiếu, không hiển thị"
    )
    normalized_value: str = Field(
        description="Giá trị đã định dạng để điền vào hợp đồng — thứ người dùng nhìn thấy"
    )
    plausibility: float = Field(
        ge=0.0, le=1.0, description="Ước lượng chủ quan của LLM, KHÔNG phải cosine similarity"
    )
    fact_ref: str = Field(default="", description="Mã fact nguồn, vd 'FACT_3' — rỗng nếu không chắc")


class TruongDaDienTho(BaseModel):
    field_key: str = Field(description="Chép nguyên văn field_key đã cho, không đổi")
    candidates: list[UngVienTruong] = Field(
        default_factory=list,
        description="Tối đa 5, giảm dần theo plausibility, RỖNG nếu không tìm thấy trong facts",
    )


class DanhSachTruongDaDienTho(BaseModel):
    fields: list[TruongDaDienTho]


class FieldCandidateResult:
    """1 ứng viên ĐÃ QUA `_kiem_tra_verbatim` — value object, mirror `PersonCandidate`.

    `value` là `normalized_value` (bản đã định dạng), KHÔNG phải `raw_quote` đã dùng để đối
    chiếu: `raw_quote` chỉ là bằng chứng, không phải thứ đem điền vào hợp đồng.
    """

    __slots__ = ("value", "plausibility", "source_fact_id", "evidence_strength")

    def __init__(
        self,
        *,
        value: str,
        plausibility: float,
        source_fact_id,
        evidence_strength: EvidenceStrength = EvidenceStrength.NONE,
    ) -> None:
        self.value = value
        self.plausibility = plausibility
        self.source_fact_id = source_fact_id
        self.evidence_strength = evidence_strength


class FilledFieldResult:
    """Kết quả điền 1 trường — value object trả cho `ContractFillService` ghi DB."""

    __slots__ = (
        "field_key",
        "value",
        "confidence",
        "needs_review",
        "source_fact_id",
        "candidates",
        "evidence_strength",
        "reason_code",
    )

    def __init__(
        self,
        *,
        field_key: str,
        value: str | None,
        confidence: float,
        needs_review: bool,
        source_fact_id,
        candidates: list[FieldCandidateResult],
        evidence_strength: EvidenceStrength = EvidenceStrength.NONE,
        reason_code: ReasonCode = ReasonCode.NO_EVIDENCE,
    ) -> None:
        self.field_key = field_key
        self.value = value
        self.confidence = confidence
        self.needs_review = needs_review
        self.source_fact_id = source_fact_id
        self.candidates = candidates
        self.evidence_strength = evidence_strength
        self.reason_code = reason_code


class FieldMapper:
    """Không giữ state giữa các lần gọi — tạo mới mỗi lần dùng, giống quy ước
    `TemplateFieldParser`/`FactReviewService`."""

    def __init__(
        self,
        *,
        confidence_threshold: float,
        verbatim_similarity_threshold: float = _NGUONG_GIONG_NHAU,
    ) -> None:
        self._nguong_tin_cay = confidence_threshold
        self._nguong_giong_nhau = verbatim_similarity_threshold

    async def dien_cac_truong(
        self,
        fields: list[TemplateField],
        facts: list[Fact],
        segments: list[TranscriptSegment],
    ) -> list[FilledFieldResult]:
        """Điểm vào chính — gọi từ `fill_document_job` (RQ)."""
        if not fields:
            return []

        from src.services.minutes_field_resolver import chuan_hoa_field_key

        ket_qua_theo_key = {
            field.field_key: self._truong_rong(
                field.field_key, reason_code=ReasonCode.NO_SOURCE_AVAILABLE
            )
            for field in fields
            if chuan_hoa_field_key(field.field_key) in KHONG_CO_NGUON
        }
        fields_co_nguon = [field for field in fields if field.field_key not in ket_qua_theo_key]
        if not fields_co_nguon:
            return self._log_ket_qua([ket_qua_theo_key[field.field_key] for field in fields])
        if not facts:
            # Không có fact nào (job chưa tóm tắt xong, hoặc cuộc họp không trích được gì) ->
            # mọi trường để trống, KHÔNG gọi LLM (không có gì để nó đọc).
            ket_qua_theo_key.update(
                {f.field_key: self._truong_rong(f.field_key) for f in fields_co_nguon}
            )
            return self._log_ket_qua([ket_qua_theo_key[field.field_key] for field in fields])

        ma_theo_fact = {f.id: f"FACT_{i}" for i, f in enumerate(facts, start=1)}
        fact_id_theo_ma = {ma: fact_id for fact_id, ma in ma_theo_fact.items()}
        fact_theo_ma = {ma_theo_fact[fact.id]: fact for fact in facts}

        try:
            llm = get_structured_llm(DanhSachTruongDaDienTho, temperature=0.0)
            prompt = _MAP_PROMPT.format(
                danh_sach_truong=self._dinh_dang_truong(fields_co_nguon),
                danh_sach_fact=self._dinh_dang_fact(facts, ma_theo_fact),
            )
            ket_qua: DanhSachTruongDaDienTho = await ainvoke_ket_qua(
                llm, prompt, ten="FieldMapper"
            )
        except Exception as exc:
            logger.warning(
                "FieldMapper: LLM thất bại (%s) — mọi trường để trống, cần điền tay", exc
            )
            ket_qua_theo_key.update(
                {
                    f.field_key: self._truong_rong(
                        f.field_key, reason_code=ReasonCode.LLM_FAILED
                    )
                    for f in fields_co_nguon
                }
            )
            return self._log_ket_qua(
                [ket_qua_theo_key[field.field_key] for field in fields]
            )

        # Giữ riêng từng loại nguồn để không biến một quote ở FACT_17 thành citation FACT_3.
        # Mỗi kho vẫn chỉ chuẩn hoá đúng một lần cho cả mẫu.
        kho_segments = self._chuan_hoa_kho(self._gom_van_ban_doi_chieu(segments, []))
        kho_facts = self._chuan_hoa_kho(self._gom_van_ban_doi_chieu([], facts))
        kho_theo_fact = {
            ma: self._chuan_hoa_kho([fact.content]) for ma, fact in fact_theo_ma.items()
        }
        van_ban_theo_fact = {ma: fact.content for ma, fact in fact_theo_ma.items()}

        theo_key = {t.field_key: t for t in ket_qua.fields}
        ket_qua_theo_key.update({
            f.field_key:
            self._xu_ly_mot_truong(
                f.field_key,
                theo_key.get(f.field_key),
                kho_segments,
                kho_facts,
                kho_theo_fact,
                van_ban_theo_fact,
                fact_id_theo_ma,
            )
            for f in fields_co_nguon
        })
        return self._log_ket_qua([ket_qua_theo_key[field.field_key] for field in fields])

    def _xu_ly_mot_truong(
        self,
        field_key: str,
        tho: TruongDaDienTho | None,
        kho_segments: list[str],
        kho_facts: list[str],
        kho_theo_fact: dict[str, list[str]],
        van_ban_theo_fact: dict[str, str],
        fact_id_theo_ma: dict[str, object],
    ) -> FilledFieldResult:
        if tho is None:
            return self._truong_rong(field_key)

        from src.services.minutes_field_resolver import chuan_hoa_field_key

        key_chuan = chuan_hoa_field_key(field_key)
        ung_vien_that: list[FieldCandidateResult] = []
        reason_loai = ReasonCode.NO_EVIDENCE
        for c in tho.candidates[:5]:
            gia_tri = self._chon_gia_tri_hien_thi(c)
            if not gia_tri:
                continue
            # Đối chiếu `raw_quote`, KHÔNG đối chiếu giá trị đã chuẩn hoá — đây chính là điểm
            # sửa của V2. LLM không trả `raw_quote` thì lùi về đối chiếu `normalized_value`
            # (giữ bất biến "phải có bằng chứng", chỉ là khắt khe hơn cho ứng viên đó).
            bang_chung = (c.raw_quote or "").strip() or gia_tri
            do_manh = self._xac_dinh_bang_chung(
                bang_chung,
                c.fact_ref,
                kho_segments=kho_segments,
                kho_facts=kho_facts,
                kho_theo_fact=kho_theo_fact,
            )
            if do_manh is EvidenceStrength.NONE:
                continue
            if key_chuan in TRUONG_NHAY_CAM:
                if do_manh is not EvidenceStrength.EXACT_SOURCE:
                    reason_loai = ReasonCode.ROLE_REQUIRES_EXPLICIT_EVIDENCE
                    continue
                if not self._co_neo_tu_vung(
                    key_chuan, van_ban_theo_fact.get(c.fact_ref, "")
                ):
                    reason_loai = ReasonCode.SENSITIVE_FIELD_SEMANTIC_MISMATCH
                    continue
                if key_chuan in TRUONG_SO_PHIEU and not self._so_phieu_khop_bang_chung(
                    key_chuan, gia_tri, van_ban_theo_fact.get(c.fact_ref, "")
                ):
                    reason_loai = ReasonCode.SENSITIVE_FIELD_SEMANTIC_MISMATCH
                    continue
            if not self._dung_hinh_dang(key_chuan, gia_tri):
                reason_loai = ReasonCode.VALUE_SHAPE_MISMATCH
                continue
            ung_vien_that.append(
                FieldCandidateResult(
                    value=gia_tri,
                    plausibility=max(0.0, min(1.0, c.plausibility)),
                    source_fact_id=(
                        fact_id_theo_ma.get(c.fact_ref)
                        if do_manh is EvidenceStrength.EXACT_SOURCE
                        else None
                    ),
                    evidence_strength=do_manh,
                )
            )
        ung_vien_that.sort(key=self._diem_ung_vien, reverse=True)

        if not ung_vien_that:
            return self._truong_rong(field_key, reason_code=reason_loai)

        tot_nhat = ung_vien_that[0]
        confidence, needs_review = self._chinh_sach_tin_cay(tot_nhat)
        if key_chuan in TRUONG_NHAY_CAM:
            needs_review = True
        if (
            len(ung_vien_that) > 1
            and ung_vien_that[1].plausibility == tot_nhat.plausibility
            and ung_vien_that[1].evidence_strength is EvidenceStrength.EXACT_SOURCE
            and tot_nhat.evidence_strength is EvidenceStrength.EXACT_SOURCE
            and ung_vien_that[1].value != tot_nhat.value
        ):
            needs_review = True
        return FilledFieldResult(
            field_key=field_key,
            value=tot_nhat.value,
            confidence=confidence,
            needs_review=needs_review,
            source_fact_id=tot_nhat.source_fact_id,
            candidates=ung_vien_that,
            evidence_strength=tot_nhat.evidence_strength,
            reason_code=self._reason_cho_bang_chung(tot_nhat.evidence_strength),
        )

    @staticmethod
    def _co_neo_tu_vung(field_key: str, evidence: str) -> bool:
        van_ban_goc = " ".join(evidence.casefold().split())
        van_ban = " ".join(bo_dau(evidence, ke_ca_chu_d=True).casefold().split())
        return any(
            re.search(rf"(?<!\w){re.escape(neo)}(?!\w)", van_ban)
            for neo in NEO_TU_VUNG.get(field_key, ())
        ) or any(
            re.search(rf"(?<!\w){re.escape(neo)}(?!\w)", van_ban_goc)
            for neo in NEO_TU_VUNG_CO_DAU.get(field_key, ())
        )

    @staticmethod
    def _dung_hinh_dang(field_key: str, value: str) -> bool:
        if field_key not in TRUONG_HINH_DANG:
            return True
        value = " ".join(bo_dau(value, ke_ca_chu_d=True).casefold().split())
        if field_key == "nam":
            nam = re.fullmatch(r"(?:nam\s+)?(\d{4})", value)
            return bool(nam) and 1900 <= int(nam.group(1)) <= 2200
        if field_key == "gio":
            gio_phut = re.fullmatch(r"(\d{1,2})(?::|h)(\d{2})", value.casefold())
            if gio_phut:
                return 0 <= int(gio_phut.group(1)) <= 23 and 0 <= int(gio_phut.group(2)) <= 59
            gio = re.fullmatch(r"(\d{1,2})(?:\s+gio)?", value)
            return bool(gio) and 0 <= int(gio.group(1)) <= 23
        nhan = {"ngay": "ngay", "thang": "thang", "phut": "phut"}[field_key]
        so_co_nhan = re.fullmatch(rf"(?:{nhan}\s+)?(\d{{1,2}})(?:\s+{nhan})?", value)
        if not so_co_nhan:
            return False
        so = int(so_co_nhan.group(1))
        if field_key == "ngay":
            return 1 <= so <= 31
        if field_key == "thang":
            return 1 <= so <= 12
        return 0 <= so <= 59

    @staticmethod
    def _so_phieu_khop_bang_chung(field_key: str, value: str, evidence: str) -> bool:
        """Chỉ nhận số phiếu được nêu cạnh đúng loại phiếu trong fact nguồn."""
        so_trong_gia_tri = re.fullmatch(r"\D*(\d+)\D*", value.strip())
        if so_trong_gia_tri is None:
            return False

        van_ban = " ".join(bo_dau(evidence, ke_ca_chu_d=True).casefold().split())
        cum = {
            "so_phieu_tan_thanh": "phieu tan thanh",
            "so_phieu_khong_tan_thanh": "phieu khong tan thanh",
            "so_phieu_trang": "phieu trang",
        }[field_key]
        mau = (
            rf"(?<!\w)(\d+)\s+{re.escape(cum)}(?!\w)",
            rf"(?<!\w){re.escape(cum)}\D{{0,10}}(\d+)(?!\w)",
        )
        so_trong_bang_chung = {
            ket_qua.group(1)
            for pattern in mau
            for ket_qua in re.finditer(pattern, van_ban)
        }
        return so_trong_gia_tri.group(1) in so_trong_bang_chung

    def _chinh_sach_tin_cay(self, ung_vien: FieldCandidateResult) -> tuple[float, bool]:
        """LLM plausibility chỉ là một tín hiệu; nguồn yếu không bao giờ auto-fill."""
        if ung_vien.evidence_strength is EvidenceStrength.EXACT_SOURCE:
            return ung_vien.plausibility, ung_vien.plausibility < self._nguong_tin_cay
        if ung_vien.evidence_strength is EvidenceStrength.TRANSCRIPT_MATCH:
            return min(ung_vien.plausibility, 0.6), True
        if ung_vien.evidence_strength is EvidenceStrength.OTHER_FACT_MATCH:
            return min(ung_vien.plausibility, 0.4), True
        return 0.0, True

    def _xac_dinh_bang_chung(
        self,
        raw_quote: str,
        fact_ref: str,
        *,
        kho_segments: list[str],
        kho_facts: list[str],
        kho_theo_fact: dict[str, list[str]],
    ) -> EvidenceStrength:
        """Xác định nguồn thật theo thứ tự mạnh nhất, không tin `fact_ref` do LLM khai."""
        kho_fact_da_khai = kho_theo_fact.get(fact_ref, [])
        if self._khop_kho_chuan(raw_quote, kho_fact_da_khai):
            return EvidenceStrength.EXACT_SOURCE
        if self._khop_kho_chuan(raw_quote, kho_segments):
            return EvidenceStrength.TRANSCRIPT_MATCH
        if self._khop_kho_chuan(raw_quote, kho_facts):
            return EvidenceStrength.OTHER_FACT_MATCH
        return EvidenceStrength.NONE

    @staticmethod
    def _reason_cho_bang_chung(do_manh: EvidenceStrength) -> ReasonCode:
        return {
            EvidenceStrength.EXACT_SOURCE: ReasonCode.EXACT_SOURCE_MATCH,
            EvidenceStrength.TRANSCRIPT_MATCH: ReasonCode.TRANSCRIPT_MATCH,
            EvidenceStrength.OTHER_FACT_MATCH: ReasonCode.OTHER_FACT_MATCH,
            EvidenceStrength.NONE: ReasonCode.NO_EVIDENCE,
        }[do_manh]

    def _truong_rong(
        self,
        field_key: str,
        *,
        reason_code: ReasonCode = ReasonCode.NO_EVIDENCE,
    ) -> FilledFieldResult:
        """Không có ứng viên nào sống sót qua `_kiem_tra_verbatim` (hoặc LLM không trả gì) —
        ĐÂY LÀ KẾT QUẢ ĐÚNG khi cuộc họp không nói tới trường này, không phải lỗi."""
        return FilledFieldResult(
            field_key=field_key,
            value=None,
            confidence=0.0,
            needs_review=True,
            source_fact_id=None,
            candidates=[],
            evidence_strength=EvidenceStrength.NONE,
            reason_code=reason_code,
        )

    @staticmethod
    def _log_ket_qua(results: list[FilledFieldResult]) -> list[FilledFieldResult]:
        for result in results:
            decision = (
                "EMPTY"
                if result.value is None
                else "REVIEW"
                if result.needs_review
                else "AUTO_FILL"
            )
            logger.info(
                "Fill decision field_key=%s role=%s resolver=field_mapper "
                "has_source_fact=%s evidence_strength=%s reason_code=%s "
                "needs_review=%s decision=%s",
                result.field_key,
                None,
                result.source_fact_id is not None,
                result.evidence_strength.value,
                result.reason_code.value,
                result.needs_review,
                decision,
            )
        return results

    def _kiem_tra_verbatim(
        self,
        raw_quote: str,
        segments: list[TranscriptSegment],
        facts: list[Fact] | None = None,
    ) -> bool:
        """Python THUẦN, KHÔNG hỏi LLM: `raw_quote` có thật sự xuất hiện trong evidence không.

        Tham số là `raw_quote` (cụm chép nguyên văn), KHÔNG phải giá trị đã chuẩn hoá — xem
        docstring đầu file về lý do tách hai vai.

        Đây là bản tiện dụng (tự dựng + chuẩn hoá kho mỗi lần gọi), dùng cho test và cho lời
        gọi lẻ. Đường chạy thật trong `dien_cac_truong` dùng `_khop_kho_chuan` với kho đã
        chuẩn hoá sẵn để khỏi làm lại việc này cho từng ứng viên.
        """
        kho = self._gom_van_ban_doi_chieu(segments, facts or [])
        return self._khop_kho_chuan(raw_quote, self._chuan_hoa_kho(kho))

    def _khop_kho_chuan(self, raw_quote: str, kho_chuan: list[str]) -> bool:
        """Đối chiếu 2 tầng: khớp tuyệt đối trước (rẻ, bắt đa số), trượt cửa sổ mờ sau."""
        quote_chuan = self._chuan_hoa(raw_quote or "")
        if not quote_chuan or not kho_chuan:
            return False

        for van_ban in kho_chuan:
            if quote_chuan in van_ban:
                return True

        # Chuỗi quá ngắn thì DỪNG ở khớp tuyệt đối — nới lỏng ở đây gây nhận nhầm nhiều hơn
        # là cứu được dữ liệu (xem `_DO_DAI_TOI_THIEU_DE_NOI_LONG`).
        if len(quote_chuan) < _DO_DAI_TOI_THIEU_DE_NOI_LONG:
            return False

        for van_ban in kho_chuan:
            if self._khop_gan_dung(quote_chuan, van_ban):
                return True
        return False

    def _khop_gan_dung(self, quote_chuan: str, van_ban_chuan: str) -> bool:
        """Trượt cửa sổ theo TỪ rồi chấm bằng `SequenceMatcher`.

        Không chấm thẳng `SequenceMatcher(quote, cả_đoạn)`: đoạn transcript dài gấp nhiều lần
        cụm cần tìm sẽ luôn cho tỉ lệ rất thấp dù cụm đó nằm gọn bên trong (vd cụm 20 ký tự
        trong đoạn 500 ký tự chỉ đạt ~0.08) — phải so với phần TƯƠNG ĐƯƠNG ĐỘ DÀI.
        """
        tu_quote = quote_chuan.split()
        tu_van_ban = van_ban_chuan.split()
        if not tu_quote or not tu_van_ban:
            return False

        so_tu = len(tu_quote)
        so_trong_quote = self._cac_so(quote_chuan)
        matcher = SequenceMatcher(None, quote_chuan, "", autojunk=False)

        # Cho cửa sổ lệch +-1 từ: ASR hay nuốt/thêm đúng một hư từ ("là", "vào", "khoảng").
        for do_dai in (so_tu - 1, so_tu, so_tu + 1):
            if do_dai < 1 or do_dai > len(tu_van_ban):
                continue
            for bat_dau in range(0, len(tu_van_ban) - do_dai + 1):
                cua_so = " ".join(tu_van_ban[bat_dau : bat_dau + do_dai])
                matcher.set_seq2(cua_so)
                # 2 chặn rẻ tiền trước khi tính ratio() thật: cả hai đều là CHẶN TRÊN của
                # ratio(), nên bỏ qua ở đây không thể bỏ sót ca lẽ ra đạt ngưỡng.
                if matcher.real_quick_ratio() < self._nguong_giong_nhau:
                    continue
                if matcher.quick_ratio() < self._nguong_giong_nhau:
                    continue
                if not self._so_deu_co_mat(so_trong_quote, self._cac_so(cua_so)):
                    continue
                if matcher.ratio() >= self._nguong_giong_nhau:
                    return True
        return False

    @staticmethod
    def _cac_so(text: str) -> list[str]:
        """Các cụm chữ số trong chuỗi ĐÃ chuẩn hoá (dấu câu đã thành khoảng trắng).

        Nhờ `_chuan_hoa` bỏ dấu câu trước, "20/08/2026" và "20-08-2026" cùng ra
        ["20", "08", "2026"] — khác biệt định dạng ngày không bị tính là khác số.
        """
        return re.findall(r"\d+", text)

    @staticmethod
    def _so_deu_co_mat(so_quote: list[str], so_cua_so: list[str]) -> bool:
        """Mọi cụm số trong quote phải có mặt NGUYÊN VẸN trong cửa sổ (so theo bội số).

        Đây là hàng rào cứng bù cho điểm mù của `SequenceMatcher` (xem `_NGUONG_GIONG_NHAU`):
        chữ được phép lệch vì ASR nghe nhầm chữ là chuyện thường và ít hại; SỐ thì không —
        sai một chữ số trong hợp đồng là sai số tiền, sai ngày, sai mã số thuế.

        So theo bội số chứ không theo tập hợp: quote "200 và 200" đòi cửa sổ phải có ĐỦ hai
        lần "200", không phải một lần.
        """
        con_lai = list(so_cua_so)
        for so in so_quote:
            if so not in con_lai:
                return False
            con_lai.remove(so)
        return True

    @staticmethod
    def _chon_gia_tri_hien_thi(c: UngVienTruong) -> str:
        """Giá trị đem điền = `normalized_value`; LLM bỏ trống thì lùi về `raw_quote`."""
        gia_tri = (c.normalized_value or "").strip()
        if gia_tri:
            return gia_tri
        return (c.raw_quote or "").strip()

    @staticmethod
    def _gom_van_ban_doi_chieu(
        segments: list[TranscriptSegment], facts: list[Fact]
    ) -> list[str]:
        """Kho đối chiếu = transcript (CẢ `text_cleaned` lẫn `text_raw`) + nội dung facts.

        Lấy cả hai bản transcript chứ không `cleaned or raw` như V1: bản cleaned đã được
        Curator chuẩn hoá số/tên riêng, bản raw giữ nguyên lời nói — cụm cần tìm có thể nằm ở
        bản này mà không nằm ở bản kia, giữ cả hai thì không mất ca nào.

        Facts nằm trong kho vì prompt CHỈ đưa facts cho LLM đọc (xem cảnh báo đầu file).
        """
        kho: list[str] = []
        for s in segments:
            for van_ban in (s.text_cleaned, s.text_raw):
                if van_ban:
                    kho.append(van_ban)
        for f in facts:
            if f.content:
                kho.append(f.content)
        return kho

    @classmethod
    def _chuan_hoa_kho(cls, kho: list[str]) -> list[str]:
        da_chuan: list[str] = []
        for van_ban in kho:
            chuan = cls._chuan_hoa(van_ban)
            if chuan:
                da_chuan.append(chuan)
        return da_chuan

    @staticmethod
    def _chuan_hoa(text: str) -> str:
        """Hạ chữ thường + bỏ dấu câu + gộp khoảng trắng.

        Bỏ dấu câu để "20/08/2026", "20-08-2026" và "20 08 2026" quy về cùng một dạng — chính
        lớp khác biệt khiến V1 trượt. `\\w` trên chuỗi Python đã bao gồm chữ có dấu tiếng Việt
        nên tiếng Việt KHÔNG bị mất ký tự ở bước này.
        """
        khong_dau_cau = re.sub(r"[^\w\s]", " ", text)
        return re.sub(r"\s+", " ", khong_dau_cau.casefold()).strip()

    @staticmethod
    def _diem_ung_vien(c: FieldCandidateResult) -> float:
        return c.plausibility

    @staticmethod
    def _dinh_dang_truong(fields: list[TemplateField]) -> str:
        return "\n".join(f"- {f.field_key} ({f.field_type}): {f.label}" for f in fields)

    @staticmethod
    def _dinh_dang_fact(facts: list[Fact], ma_theo_fact: dict) -> str:
        return "\n".join(
            f"[{ma_theo_fact[f.id]}] ({f.type}) {f.content}" for f in facts
        )


# GHI CHÚ ĐỂ LÀM SAU (không thuộc phạm vi bản sửa này):
# Muốn `raw_quote` thật sự là "nguyên văn TRANSCRIPT" chứ không phải "nguyên văn FACT", phải
# đưa transcript vào chính prompt (kèm cắt bớt theo độ dài hoặc lọc theo fact liên quan, vì
# cuộc họp 4 tiếng vượt xa context). Khi đó bỏ `facts` khỏi `_gom_van_ban_doi_chieu` là khôi
# phục được bảo đảm mạnh của V1 mà không dựng lại lỗi "mọi trường đều trống".
