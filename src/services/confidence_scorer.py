"""Chấm độ tin cậy STT — HITL #1 của tính năng hợp đồng
(docs/planning/contract_autofill_plan.md §5.1).

LỆCH SO VỚI BẢN PHÁC THẢO TRONG PLAN (ghi lại ở đây để không ai ngỡ ngàng khi đọc code):
plan phác thảo `cham_doan(avg_logprob, no_speech_prob)` theo ĐOẠN Whisper gốc. Lúc nối dây
thật mới thấy KHÔNG khớp kiến trúc — một "turn" (`SpeakerTurn`/`Segment`, ánh xạ 1-1 với
`TranscriptSegment`) được GHÉP từ nhiều đoạn Whisper gốc theo ranh giới người nói
(`_assign_words_to_turns`/`_assign_turns`), nên `avg_logprob` của một đoạn Whisper gốc không
còn tương ứng 1-1 với 1 turn nữa.

Tín hiệu THẬT SỰ có ở đúng độ chi tiết của 1 turn: `min()` của `word.probability` từng từ đã
gộp vào turn đó (`_do_tin_cay_toi_thieu` trong `diarize_stt.py`/`modal_app.py`) — tự nó đã bắt
được cả hai lớp lỗi mà plan định tách hai ngưỡng để bắt riêng: turn nhìn chung yếu (nhiều từ
xác suất thấp -> min thấp) VÀ turn ổn nhưng có đúng 1 từ/số nghe nhầm (chỉ từ đó thấp -> min
vẫn thấp). Vì vậy ở đây chỉ còn MỘT ngưỡng (`stt_confidence_threshold`), không phải hai.
"""

from __future__ import annotations

from src.config import Settings


class ConfidenceScorer:
    """Một instance ứng với một `Settings` — tạo mới mỗi lần dùng, không giữ state giữa các
    lần gọi (giống quy ước `FactReviewService`: instance rẻ, không cache gì tốn kém)."""

    def __init__(self, settings: Settings) -> None:
        self._nguong = settings.stt_confidence_threshold

    def can_xem_lai(self, confidence: float | None) -> bool:
        """True nếu đoạn cần người dùng xác nhận lại trước khi tóm tắt.

        `confidence=None` (không đo được — job cũ trước khi có cột này, hoặc không từ nào có
        `probability`) -> KHÔNG bắt xem lại. Cùng triết lý `facts.embedding IS NULL` không
        chặn RAG: thiếu tín hiệu thì bỏ qua bước đó, không suy diễn ra "chắc là tệ".
        """
        if confidence is None:
            return False
        return confidence < self._nguong

    def do_luong_duoc(self, confidence: float | None) -> bool:
        """True khi worker STT đã trả tín hiệu độ tin cậy cho đoạn."""
        return confidence is not None
