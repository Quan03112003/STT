"""Kiểm một `due_date` có được NÓI RÕ trong transcript không — Python thuần, không gọi LLM.

VÌ SAO CẦN: prompt của Fact Extractor đã ghi *"không suy ra ngày nếu họp không nói"* nhưng
LLM không tuân thủ. Ca thật đo được trên Neon 2026-08-13 (xem docs/architecture/18 §1.6):

    nguồn    : "phấn đấu trong quý hai năm hai ngàn không trăm hai mươi bảy hoàn thành..."
    due_date : 2027-06-30      ← không ai nói ngày 30/6

"Quý 2/2027" là khoảng ba tháng, bị biến thành một ngày cụ thể. Với hợp đồng đó là một mốc
phạt không bên nào từng đồng ý.

THIẾT KẾ HUMAN-IN-THE-LOOP: class này KHÔNG xoá giá trị suy diễn — chỉ trả lời câu hỏi "ngày
này có bằng chứng trực tiếp không". Người gọi (`validate_fact_evidence`) quyết định giữ
`due_date` làm gợi ý mặc định và gắn cờ `needs_review`, để người dùng nghe lại đoạn ghi âm rồi
tự chốt — không phải hệ thống tự ý xoá hay tự ý giữ.

CÁCH KIỂM: tìm trong lời nói một cụm chỉ ngày THẬT SỰ có cả ngày lẫn tháng (và năm nếu có nói),
rồi so với `due_date`. Nguồn chỉ nói "quý hai", "cuối năm" thì không có bộ ba (ngày, tháng,
năm) nào để khớp → coi như không được nói rõ.

VÌ SAO KHÔNG dùng LLM để kiểm: xem docs/architecture/18 §1.1 — dự án đã đo và biết LLM tự
kiểm không bắt được lớp lỗi "hai giá trị đều hợp lý". Ngày tháng có luật rõ ràng, kiểm bằng
luật là đủ và tất định.

LƯU Ý VỀ ĐẦU VÀO: PhoWhisper trả số dạng CHỮ, không dấu câu
("ba mươi tháng sáu năm hai ngàn không trăm hai mươi sáu"), nên không thể tìm "30/6" bằng so
chuỗi thường. Class này đọc được cả hai dạng: chữ và chữ số.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import date


def bo_dau(text: str, *, ke_ca_chu_d: bool = False) -> str:
    """Bỏ dấu tiếng Việt; tuỳ chọn đổi cả ``đ`` khi người gọi cần so từ khoá."""
    tach = unicodedata.normalize("NFD", text.lower())
    ket_qua = "".join(ky_tu for ky_tu in tach if not unicodedata.combining(ky_tu))
    return ket_qua.replace("đ", "d") if ke_ca_chu_d else ket_qua


class VietnameseDateGrounding:
    """Bộ phân tích ngày tháng tiếng Việt nói — không giữ trạng thái, mọi method đều thuần."""

    # Chữ số hàng đơn vị. Tiếng Việt có nhiều biến thể cho cùng một số:
    #   4 = "bốn" / "tư" (ngày tư)      5 = "năm" / "lăm" / "nhăm" (hai mươi lăm)
    #   1 = "một" / "mốt" (ba mươi mốt) 7 = "bảy" / "bẩy" (phương ngữ)
    _DON_VI: dict[str, int] = {
        "khong": 0, "mot": 1,
        "hai": 2, "ba": 3, "bon": 4, "tu": 4,
        "nam": 5, "lam": 5, "nham": 5,
        "sau": 6, "bay": 7, "bo": 7,
        "tam": 8, "chin": 9,
    }

    _TU_CHI_NGAY: frozenset[str] = frozenset({"ngay", "mung", "mong"})

    @staticmethod
    def _bo_dau(text: str) -> str:
        """Bỏ dấu tiếng Việt để so khớp bền hơn với lỗi chính tả của ASR."""
        return bo_dau(text)

    @classmethod
    def _doc_so(cls, tokens: list[str], vi_tri: int) -> tuple[int | None, int]:
        """Đọc một số 1–31 bắt đầu từ `tokens[vi_tri]`. Trả `(giá_trị, chỉ_số_kế_tiếp)`.

        Nhận cả chữ số ("30") lẫn chữ ("ba mươi mốt"). Trả `(None, vi_tri)` nếu không đọc được.
        """
        if vi_tri >= len(tokens):
            return None, vi_tri

        token_hien_tai = tokens[vi_tri]

        if token_hien_tai.isdigit():
            gia_tri = int(token_hien_tai)
            if 1 <= gia_tri <= 31:
                return gia_tri, vi_tri + 1
            return None, vi_tri

        if token_hien_tai == "muoi":
            if vi_tri + 1 < len(tokens) and tokens[vi_tri + 1] in cls._DON_VI:
                don_vi = cls._DON_VI[tokens[vi_tri + 1]]
                if don_vi != 0:
                    return 10 + don_vi, vi_tri + 2
            return 10, vi_tri + 1

        if token_hien_tai in cls._DON_VI and vi_tri + 1 < len(tokens) and tokens[vi_tri + 1] == "muoi":
            chuc = cls._DON_VI[token_hien_tai]
            if chuc in (2, 3):
                if vi_tri + 2 < len(tokens) and tokens[vi_tri + 2] in cls._DON_VI:
                    don_vi = cls._DON_VI[tokens[vi_tri + 2]]
                    if don_vi != 0:
                        return chuc * 10 + don_vi, vi_tri + 3
                return chuc * 10, vi_tri + 2

        if token_hien_tai in cls._DON_VI:
            gia_tri = cls._DON_VI[token_hien_tai]
            if gia_tri != 0:
                return gia_tri, vi_tri + 1

        return None, vi_tri

    @classmethod
    def _doc_nam(cls, tokens: list[str], vi_tri: int) -> tuple[int | None, int]:
        """Đọc năm sau chữ "năm": "2026", hoặc "hai ngàn không trăm hai mươi sáu"."""
        if vi_tri >= len(tokens):
            return None, vi_tri

        token_hien_tai = tokens[vi_tri]

        if token_hien_tai.isdigit() and len(token_hien_tai) == 4:
            return int(token_hien_tai), vi_tri + 1

        if token_hien_tai in cls._DON_VI and vi_tri + 1 < len(tokens) and tokens[vi_tri + 1] in {"ngan", "nghin"}:
            nghin = cls._DON_VI[token_hien_tai] * 1000
            con_tro = vi_tri + 2
            if con_tro + 1 < len(tokens) and tokens[con_tro] == "khong" and tokens[con_tro + 1] == "tram":
                con_tro += 2
            phan_du, ke_tiep = cls._doc_so(tokens, con_tro)
            if phan_du is not None:
                return nghin + phan_du, ke_tiep
            return nghin, con_tro

        return None, vi_tri

    @classmethod
    def _bo_ba_dang_chu(cls, text_bo_dau: str) -> set[tuple[int, int, int | None]]:
        """Quét dạng CHỮ: "ngày ba mươi tháng sáu năm hai ngàn không trăm hai mươi sáu".

        Trả bộ ba `(ngày, tháng, năm)` — `năm = None` khi lời nói không kèm năm.
        """
        tokens = re.findall(r"[a-z]+|\d+", text_bo_dau)
        ket_qua: set[tuple[int, int, int | None]] = set()

        for chi_so, token in enumerate(tokens):
            if token != "thang":
                continue
            thang, sau_thang = cls._doc_so(tokens, chi_so + 1)
            if thang is None or not 1 <= thang <= 12:
                continue

            nam: int | None = None
            if sau_thang < len(tokens) and tokens[sau_thang] == "nam":
                nam, _ = cls._doc_nam(tokens, sau_thang + 1)

            # Lùi lại tìm số ngày ngay trước chữ "tháng". Thử cụm dài trước (3 token:
            # "ba mươi mốt") rồi ngắn dần — tránh đọc nhầm "mốt" thành ngày 1.
            for do_lui in (3, 2, 1):
                vi_tri_ngay = chi_so - do_lui
                if vi_tri_ngay < 0:
                    continue
                ngay, ke_tiep = cls._doc_so(tokens, vi_tri_ngay)
                if ngay is None or ke_tiep != chi_so or not 1 <= ngay <= 31:
                    continue
                # Chỉ nhận khi có từ chỉ ngày đứng trước ("ngày/mùng/mồng") HOẶC số đứng
                # sát "tháng". Nếu không, "12,66 héc ta ... tháng sáu" sẽ bị đọc nhầm.
                truoc_do = tokens[vi_tri_ngay - 1] if vi_tri_ngay - 1 >= 0 else ""
                if truoc_do in cls._TU_CHI_NGAY or ke_tiep == chi_so:
                    ket_qua.add((ngay, thang, nam))
                    break

        return ket_qua

    @staticmethod
    def _bo_ba_dang_so(text: str) -> set[tuple[int, int, int | None]]:
        """Quét dạng CHỮ SỐ: "30/6/2026", "30-6", "2026-06-30"."""
        ket_qua: set[tuple[int, int, int | None]] = set()

        for nam, thang, ngay in re.findall(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text):
            ket_qua.add((int(ngay), int(thang), int(nam)))

        for ngay, thang, nam in re.findall(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", text):
            ngay_int, thang_int = int(ngay), int(thang)
            if not (1 <= ngay_int <= 31 and 1 <= thang_int <= 12):
                continue
            nam_int: int | None = None
            if nam:
                nam_int = int(nam)
                if nam_int < 100:
                    nam_int += 2000
            ket_qua.add((ngay_int, thang_int, nam_int))

        return ket_qua

    @classmethod
    def cac_bo_ba_ngay(cls, text: str) -> set[tuple[int, int, int | None]]:
        """Mọi bộ ba `(ngày, tháng, năm)` được NÓI RÕ trong `text`, cả dạng chữ lẫn chữ số."""
        return cls._bo_ba_dang_so(text) | cls._bo_ba_dang_chu(cls._bo_dau(text))

    @classmethod
    def ngay_duoc_noi_ro(cls, due: date, texts: Iterable[str]) -> bool:
        """`due` có được nói rõ trong bất kỳ đoạn nào không?

        Quy tắc so khớp:
        - Ngày và tháng PHẢI khớp.
        - Năm: lời nói CÓ nêu năm thì phải khớp; KHÔNG nêu thì bỏ qua (nói "trước ngày 30/6"
          không kèm năm là chuyện bình thường).

        PHẢI so năm — một đoạn transcript dài có thể chứa "ba mươi tháng sáu năm 2026" ở chỗ
        này và "quý hai năm 2027" ở chỗ khác. Chỉ so ngày+tháng thì một `due_date` bịa vẫn có
        thể khớp nhầm vào mốc thật của năm khác và lọt qua.
        """
        for text in texts:
            if not text:
                continue
            for ngay, thang, nam in cls.cac_bo_ba_ngay(text):
                if (ngay, thang) != (due.day, due.month):
                    continue
                if nam is None or nam == due.year:
                    return True
        return False
