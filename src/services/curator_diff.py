"""Căn RAW ↔ CLEANED theo TỪ, để UI biết chính xác chữ nào Curator đã sửa.

    text_raw     : "em đang dùng me mô ri cho ai dần"
    text_cleaned : "em đang dùng memory cho agent"
                    -> [unchanged "em"] [unchanged "đang"] [unchanged "dùng"]
                       [curator_corrected "memory" <- "me mô ri"]
                       [unchanged "cho"]
                       [curator_corrected "agent" <- "ai dần"]

VÌ SAO KHÔNG TÔ VÀNG CẢ ĐOẠN: Curator sửa một chữ trong đoạn 40 chữ là chuyện thường; tô cả
đoạn thì người duyệt vẫn phải dò bằng mắt đúng như khi chưa có Curator.

VÌ SAO CĂN TRÊN TOKEN ĐÃ CHUẨN HOÁ: Curator có nhiệm vụ thêm dấu câu và viết hoa. Căn trên
chuỗi thô thì "họp" -> "họp." là một `replace`, và gần như MỌI token cuối câu sẽ thành vàng —
màu vàng mất hết ý nghĩa. Nên `equal` được xét theo token đã bỏ dấu câu + hạ chữ hoa, và chỉ
`replace`/`insert` (đổi TỪ thật) mới là `curator_corrected`. Token chỉ khác dấu câu/chữ hoa
vẫn giữ `unchanged` nhưng có `raw_text` để tooltip đối chiếu được.

MỐC THỜI GIAN: span lấy hợp các mốc của những TỪ THÔ mà nó thay thế — "memory" thừa hưởng
12.10–12.68 của "me mô ri". Không suy ra mốc mức âm vị. Không khôi phục được thì rơi về mốc
của cả đoạn, để bấm-nghe không bao giờ chết.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

STATUS_UNCHANGED = "unchanged"
STATUS_CORRECTED = "curator_corrected"

_PUNCT = " \t\n\"'“”‘’()[]{}<>.,!?;:…-–—"


def _khoa(token: str) -> str:
    """Khoá so khớp: bỏ dấu câu hai đầu, hạ chữ hoa, chuẩn hoá Unicode."""
    return unicodedata.normalize("NFC", token).strip(_PUNCT).casefold()


def _chuan_hoa_cau(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()


def _tu_tho(text_raw: str, words: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Danh sách từ thô kèm mốc thời gian nếu `words` thực sự khớp với `text_raw`.

    Không khớp (job cũ, nhánh fallback, người dùng đã sửa tay `text_raw`) thì trả về token
    không có mốc — span sẽ rơi về mốc của cả đoạn chứ không bịa mốc sai.
    """
    tokens = _chuan_hoa_cau(text_raw).split()
    if words:
        tu_words = [str(w.get("text") or "").strip() for w in words]
        if [t for t in tu_words if t] and _chuan_hoa_cau(" ".join(tu_words)) == _chuan_hoa_cau(text_raw):
            out: list[dict[str, Any]] = []
            for w in words:
                t = str(w.get("text") or "").strip()
                if not t:
                    continue
                out.append(
                    {
                        "text": t,
                        "start_ms": w.get("start_ms"),
                        "end_ms": w.get("end_ms"),
                        "p": w.get("p"),
                    }
                )
            return out
    return [{"text": t, "start_ms": None, "end_ms": None, "p": None} for t in tokens]


def _pham_vi(tu: list[dict[str, Any]], i1: int, i2: int) -> tuple[int | None, int | None, float | None]:
    """Hợp mốc thời gian + xác suất thấp nhất của các từ thô trong [i1, i2)."""
    lat = [w for w in tu[i1:i2] if w.get("start_ms") is not None and w.get("end_ms") is not None]
    xac_suat = [float(w["p"]) for w in tu[i1:i2] if w.get("p") is not None]
    if not lat:
        return None, None, (min(xac_suat) if xac_suat else None)
    return (
        min(int(w["start_ms"]) for w in lat),
        max(int(w["end_ms"]) for w in lat),
        (min(xac_suat) if xac_suat else None),
    )


def build_correction_spans(
    text_raw: str,
    text_cleaned: str | None,
    words: list[dict[str, Any]] | None = None,
    *,
    segment_start_ms: int | None = None,
    segment_end_ms: int | None = None,
) -> list[dict[str, Any]]:
    """Các span để hiển thị, theo ĐÚNG thứ tự chữ trong `text_cleaned`.

    Mỗi span: `{"text", "raw_text", "status", "start_ms", "end_ms", "p"}`.

    - `status="unchanged"` — một token, giữ `p`/mốc của từ thô tương ứng nên logic tô ĐỎ
      (xác suất thấp) hoạt động y như trước.
    - `status="curator_corrected"` — cụm Curator đã đổi; `raw_text` là nguyên văn PhoWhisper.

    Trả `[]` khi chưa có bản sạch — nơi gọi giữ nguyên đường hiển thị cũ.
    Xoá từ (Curator bỏ hẳn một từ) không sinh span vì không có gì để hiển thị.
    """
    sach = _chuan_hoa_cau(text_cleaned or "")
    if not sach:
        return []

    tu = _tu_tho(text_raw, words)
    tokens_tho = [w["text"] for w in tu]
    tokens_sach = sach.split()

    khoa_tho = [_khoa(t) for t in tokens_tho]
    khoa_sach = [_khoa(t) for t in tokens_sach]

    spans: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, khoa_tho, khoa_sach).get_opcodes():
        if tag == "delete":
            continue  # Curator bỏ từ: không có chữ nào để hiển thị
        if tag == "equal":
            for offset in range(j2 - j1):
                k = i1 + offset
                start_ms, end_ms, p = _pham_vi(tu, k, k + 1)
                goc = tokens_tho[k]
                hien = tokens_sach[j1 + offset]
                spans.append(
                    {
                        "text": hien,
                        # Chỉ giữ raw_text khi bề mặt thật sự khác (dấu câu/viết hoa) — để
                        # tooltip đối chiếu được mà không biến nó thành "đã sửa".
                        "raw_text": goc if goc != hien else None,
                        "status": STATUS_UNCHANGED,
                        "start_ms": start_ms if start_ms is not None else segment_start_ms,
                        "end_ms": end_ms if end_ms is not None else segment_end_ms,
                        "p": p,
                    }
                )
            continue

        # replace / insert -> Curator đã đổi cụm này
        start_ms, end_ms, p = _pham_vi(tu, i1, i2)
        spans.append(
            {
                "text": " ".join(tokens_sach[j1:j2]),
                "raw_text": " ".join(tokens_tho[i1:i2]) or None,
                "status": STATUS_CORRECTED,
                "start_ms": start_ms if start_ms is not None else segment_start_ms,
                "end_ms": end_ms if end_ms is not None else segment_end_ms,
                "p": p,
            }
        )
    return spans


def count_corrected(spans: list[dict[str, Any]]) -> int:
    return sum(1 for s in spans if s.get("status") == STATUS_CORRECTED)


def is_curator_authored(
    text_raw: str | None, text_cleaned: str | None, text_cleaned_by: str | None
) -> bool:
    """Bản sạch của đoạn này có phải do AI Curator viết không — MỘT định nghĩa cho mọi màn.

    Ba điều kiện, thiếu một là KHÔNG tô vàng:
      1. có bản sạch;
      2. tác giả được ghi rõ là "curator" (None = dòng lịch sử không rõ -> không đoán);
      3. bản sạch thật sự khác bản thô (Curator chạy mà không đổi gì thì không có gì vàng).

    Điều kiện (2) là lý do cột `text_cleaned_by` tồn tại: người dùng sửa tay cũng ghi vào
    `text_cleaned`, nên "cleaned != raw" KHÔNG chứng minh được tác giả là AI.
    """
    sach = (text_cleaned or "").strip()
    return bool(sach and text_cleaned_by == "curator" and sach != (text_raw or "").strip())


def is_curator_unresolved(
    text_raw: str | None, text_cleaned: str | None, text_cleaned_by: str | None
) -> bool:
    """Router ĐÃ gửi đoạn này sang DeepSeek, nhưng DeepSeek KHÔNG sửa được gì.

    Ba trạng thái được mã hoá bằng đúng hai cột đã có, không cần thêm cột nào:

        text_cleaned_by IS NULL          -> chưa qua router / không rõ  -> không tô
        'curator' + cleaned != raw       -> DeepSeek đã sửa             -> VÀNG
        'curator' + cleaned == raw       -> DeepSeek không sửa được     -> ĐỎ
        'human'                          -> người dùng tự sửa           -> không tô

    Ý nghĩa của trạng thái thứ ba: Risk Assessor đã chấm đoạn này là RỦI RO (P >= 0.29) và
    ta đã trả tiền cho một lượt DeepSeek, nhưng nó trả về y nguyên bản thô — hoặc guard đã
    từ chối bản nó trả về. Rủi ro vẫn còn nguyên và KHÔNG ai xử lý, nên đây chính là chỗ
    cần con người nhìn vào. Khác hẳn "chưa bao giờ được xét tới" (NULL), và đó là lý do
    hai ca này phải phân biệt được.
    """
    if text_cleaned_by != "curator":
        return False
    return (text_cleaned or "").strip() == (text_raw or "").strip()
