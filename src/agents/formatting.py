"""Kiểu `Segment` và các hàm định dạng transcript dùng chung cho mọi agent.

QUY TẮC XUYÊN SUỐT (xem `docs/architecture/03-trich-dan-nguon.md`):
**Không bao giờ đưa transcript vào LLM dưới dạng text trần.** Luôn đánh số đoạn qua
`as_numbered_transcript()` để LLM tham chiếu lại được bằng mã đoạn (`S12`) — đó là nền
của toàn bộ tính năng trích dẫn nguồn.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Segment:
    """Một đoạn transcript có mốc thời gian — ánh xạ 1-1 với bảng `transcript_segments`."""

    id: str  # mã ngắn cho LLM tham chiếu: "S0", "S1"...
    start_ms: int
    end_ms: int
    text_raw: str  # PhoWhisper trả về — Tiến ghi
    text_cleaned: str = ""  # sau Curator — Hùng ghi
    speaker_label: str | None = None  # NULL với file MP3, có giá trị ở meeting
    chunk_index: int = 0

    @property
    def text(self) -> str:
        """Bản tốt nhất hiện có: đã làm sạch thì dùng, chưa thì dùng bản thô."""
        return self.text_cleaned or self.text_raw


def ms_to_mmss(ms: int) -> str:
    """271000 -> '04:31' (hoặc '1:04:31' nếu quá 1 giờ)."""
    total = ms // 1000
    h, m, s = total // 3600, (total % 3600) // 60, total % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def as_numbered_transcript(segments: list[Segment], use_cleaned: bool = True) -> str:
    """Định dạng DUY NHẤT được phép đưa vào LLM.

        [S12 | 04:31] nội dung đoạn
        [S13 | 04:38] Nam: nội dung đoạn      <- khi biết ai nói

    Tên người chỉ được chèn khi `speaker_label` có giá trị thật. Tuyệt đối không để LLM
    đoán tên từ ngữ cảnh — gán nhầm lời cho người khác là lỗi tệ nhất trong biên bản họp.
    """
    lines = []
    for s in segments:
        who = f" {s.speaker_label}:" if s.speaker_label else ""
        body = s.text if use_cleaned else s.text_raw
        lines.append(f"[{s.id} | {ms_to_mmss(s.start_ms)}]{who} {body}")
    return "\n".join(lines)


def batched(segments: list[Segment], size: int) -> list[list[Segment]]:
    """Chia thành các lô liên tiếp, giữ nguyên thứ tự."""
    return [segments[i : i + size] for i in range(0, len(segments), size)]


# ---------------------------------------------------------------------------
# Nạp dữ liệu đầu ra của Tiến
# ---------------------------------------------------------------------------


def load_tien_output(path: str | Path) -> list[Segment]:
    """Đọc file JSON do pipeline STT của Tiến xuất ra.

    Chấp nhận cả 2 dạng, vì đầu ra thực tế hiện dùng `start` + `duration` (giây):

        {"text": "...", "start": 24.5, "duration": 6.44}    <- dạng đang có
        {"text": "...", "start_ms": 24500, "end_ms": 30940} <- dạng chuẩn hoá

    Mã đoạn `S0, S1...` được gán ở đây theo thứ tự thời gian.
    """
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw["segments"] if isinstance(raw, dict) else raw

    segments: list[Segment] = []
    for i, it in enumerate(items):
        if "start_ms" in it:
            start_ms, end_ms = int(it["start_ms"]), int(it["end_ms"])
        else:
            start_ms = round(float(it["start"]) * 1000)
            end_ms = start_ms + round(float(it["duration"]) * 1000)
        segments.append(
            Segment(
                id=f"S{i}",
                start_ms=start_ms,
                end_ms=end_ms,
                text_raw=it["text"].strip(),
                speaker_label=it.get("speaker_label"),
            )
        )
    return segments
