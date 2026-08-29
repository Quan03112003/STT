"""Kiểu dữ liệu và hàm định dạng transcript — dùng chung cho MỌI agent.

MỘT ĐỊNH DẠNG ĐẦU VÀO CHO CẢ HAI NGUỒN
Pipeline multi-agent (Curator → Analyst → Critic) chạy chung cho:

    Cuộc họp (module 5.4)  : `source_id` = meeting_id, có `speaker_label`/`speaker_user_id`
    Upload MP3 (module 5.1): `source_id` = job_id,     ba trường trên đều NULL

Nhờ vậy agent không phải rẽ nhánh theo nguồn — chúng chỉ nhận `list[Segment]`.

BLOCK
File dài được cắt sẵn thành `blocks` (mỗi block ~7-8 phút) ngay từ tầng STT. Agent tôn trọng
ranh giới block: lô gửi cho LLM KHÔNG vắt qua hai block, để ngữ cảnh trong một lần gọi luôn
thuộc cùng một mạch hội thoại.

QUY TẮC XUYÊN SUỐT (xem `docs/architecture/03-trich-dan-nguon.md`):
**Không bao giờ đưa transcript vào LLM dưới dạng text trần.** Luôn đánh số đoạn qua
`as_numbered_transcript()` để LLM tham chiếu lại được bằng mã đoạn (`S12`) — đó là nền của
toàn bộ tính năng trích dẫn nguồn.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SourceType = Literal["meeting", "audio_job"]


@dataclass
class Segment:
    """Một đoạn transcript có mốc thời gian — ánh xạ 1-1 với bảng `transcript_segments`."""

    id: str  # mã ngắn cho LLM tham chiếu: "S1", "S45"...
    start_ms: int
    end_ms: int
    text_raw: str  # PhoWhisper trả về — Tiến ghi
    text_cleaned: str = ""  # sau Curator — Hùng ghi
    # Chỉ có giá trị khi nguồn là cuộc họp (LiveKit cho mỗi người 1 track riêng).
    # Upload MP3 thì luôn NULL — 1 luồng trộn sẵn, Phase 1 không làm speaker diarization.
    speaker_label: str | None = None
    speaker_user_id: str | None = None
    block_id: str | None = None
    # Độ tin cậy STT (0..1), None = chưa đo (job cũ trước khi có HITL #1, hoặc nguồn không
    # phải audio_job). Xem `src/services/confidence_scorer.py` +
    # docs/planning/contract_autofill_plan.md §1.
    confidence: float | None = None
    # Từng từ kèm xác suất: `[{"text","start_ms","end_ms","p"}]`. Để tô đỏ đúng chữ nghe
    # sai trên màn HITL. None = không đo được (job cũ, hoặc nhánh fallback).
    words: list[dict] | None = None

    # ---- Xuất xứ định tuyến Curator (Risk Assessor V2.3 -> DeepSeek) ----
    # Chỉ sống trong RAM khi pipeline chạy; KHÔNG có cột DB tương ứng (xem STEP 10 —
    # không tự tạo migration). UI dựng lại màu vàng từ `text_raw`/`text_cleaned` +
    # `words` bằng `services/curator_diff.py`, nên không cần persist mấy trường này.
    #
    # `need_curator_probability` — P(Need-Curator) của head `need_curator`, KHÔNG phải
    # confidence PhoWhisper. None = router tắt hoặc không chấm được đoạn này.
    need_curator_probability: float | None = None
    # Tác giả bản sạch ĐANG CÓ lúc nạp vào pipeline: "curator" | "human" | None.
    # "human" là tín hiệu DỪNG cho Curator — xem `curate_segments`.
    text_cleaned_by: str | None = None
    curator_called: bool = False
    curator_provider: str | None = None
    # "not_routed" | "cleaned" | "raw_fallback"
    curator_status: str = "not_routed"

    @property
    def text(self) -> str:
        """Bản tốt nhất hiện có: đã làm sạch thì dùng, chưa thì dùng bản thô."""
        return self.text_cleaned or self.text_raw


@dataclass
class Block:
    """Một khối ~7-8 phút do tầng STT cắt sẵn, để xử lý được file dài."""

    id: str
    header: str
    start_ms: int
    end_ms: int
    segments: list[Segment] = field(default_factory=list)


@dataclass
class Transcript:
    """Toàn bộ transcript của một nguồn (một cuộc họp hoặc một file MP3)."""

    source_type: SourceType
    source_id: str | None  # meeting_id hoặc job_id
    title: str
    total_duration_sec: int
    blocks: list[Block] = field(default_factory=list)

    @property
    def segments(self) -> list[Segment]:
        """Toàn bộ đoạn, phẳng, theo thứ tự thời gian."""
        return [s for b in self.blocks for s in b.segments]

    @property
    def has_speaker(self) -> bool:
        return any(s.speaker_label for s in self.segments)


# ---------------------------------------------------------------------------
# Định dạng cho LLM
# ---------------------------------------------------------------------------


def ms_to_mmss(ms: int) -> str:
    """271000 -> '04:31' (hoặc '1:04:31' nếu quá 1 giờ)."""
    total = ms // 1000
    h, m, s = total // 3600, (total % 3600) // 60, total % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def as_numbered_transcript(segments: list[Segment], use_cleaned: bool = True) -> str:
    """Định dạng DUY NHẤT được phép đưa vào LLM.

        [S12 | 04:31] nội dung đoạn
        [S13 | 04:38] Anh Nam: nội dung đoạn      <- khi biết ai nói (cuộc họp)

    Tên người chỉ được chèn khi `speaker_label` có giá trị thật. Tuyệt đối không để LLM đoán
    tên từ ngữ cảnh — gán nhầm lời cho người khác là lỗi tệ nhất trong biên bản họp.
    """
    lines = []
    for s in segments:
        who = f" {s.speaker_label}:" if s.speaker_label else ""
        body = s.text if use_cleaned else s.text_raw
        lines.append(f"[{s.id} | {ms_to_mmss(s.start_ms)}]{who} {body}")
    return "\n".join(lines)


def as_blocked_transcript(blocks: list[Block], use_cleaned: bool = True) -> str:
    """Như `as_numbered_transcript` nhưng có tiêu đề block ngăn cách.

        === B1 | Block 1 [00:00 - 07:30] ===
        [S1 | 00:00] Host - Anh Nam: ...

    Dùng cho Analyst, để nó biết ranh giới block mà sinh `block_topics`.
    """
    out = []
    for b in blocks:
        out.append(f"=== {b.id} | {b.header} ===")
        out.append(as_numbered_transcript(b.segments, use_cleaned))
        out.append("")
    return "\n".join(out).rstrip()


def context_window(segments: list[Segment], center_id: str, radius: int = 2) -> list[Segment]:
    """Các đoạn quanh `center_id` — dùng cho Critic khi kiểm chứng một trích dẫn.

    Vì sao cần: một ý tóm tắt thường rút ra từ nhiều câu liền nhau, nhưng `evidence` chỉ trỏ
    tới một đoạn. Ví dụ có thật:

        Ý          : "Hưng đề xuất DeepSeek THAY OpenRouter cho phần gọi LLM"
        Bằng chứng : S46 "Mình dùng DeepSeek đi anh, nhưng nó không có embedding..."

    Đọc riêng S46 thì không xác nhận được vế "thay OpenRouter" và "cho phần gọi LLM" — hai
    thông tin đó nằm ở S45, câu hỏi ngay trước. Critic chỉ nhìn S46 sẽ hạ điểm oan một ý đúng.

    Cửa sổ KHÔNG vượt ra ngoài block chứa `center_id`: hai block cách nhau nhiều phút, đoạn
    cuối block trước không phải ngữ cảnh của đoạn đầu block sau.
    """
    idx = {s.id: i for i, s in enumerate(segments)}
    if center_id not in idx:
        return []
    i = idx[center_id]
    khoi = segments[i].block_id
    lo, hi = max(0, i - radius), min(len(segments), i + radius + 1)
    return [s for s in segments[lo:hi] if s.block_id == khoi or khoi is None]


def batched_by_block(blocks: list[Block], size: int) -> list[list[Segment]]:
    """Chia thành các lô ≤ `size` đoạn, KHÔNG vắt qua ranh giới block.

    Vì sao không cắt phẳng theo `size`: một lô vắt qua hai block sẽ trộn hai mạch hội thoại
    cách nhau nhiều phút, làm LLM hiểu sai ngữ cảnh khi sửa từ.
    """
    out: list[list[Segment]] = []
    for b in blocks:
        for i in range(0, len(b.segments), size):
            out.append(b.segments[i : i + size])
    return out


# ---------------------------------------------------------------------------
# Nạp dữ liệu đầu vào
# ---------------------------------------------------------------------------


def load_transcript(path: str | Path) -> Transcript:
    """Đọc file JSON đầu vào của pipeline. Xem `parse_transcript()` cho các dạng chấp nhận."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_transcript(raw, default_title=Path(path).stem)


def parse_transcript(raw: dict | list, *, default_title: str = "") -> Transcript:
    """Dựng `Transcript` từ dict/list đã parse sẵn (không đụng đĩa) — dùng khi dữ liệu đến từ
    R2/DB thay vì file, ví dụ `audio_pipeline_service.py` ghép `to_meeting_format()` thẳng vào
    đây mà không cần ghi ra file tạm rồi đọc lại.

    Chấp nhận 3 dạng:

    1. **Chuẩn** — có `blocks` (cả cuộc họp lẫn MP3 dùng chung):
       ``{"meeting_id"|"job_id", "title", "total_duration_sec", "blocks": [...]}``

    2. **Phẳng, dạng đầu ra thô của STT** (mảng, `start` + `duration` tính bằng giây):
       ``[{"text": "...", "start": 24.5, "duration": 6.44}, ...]``

    3. **Phẳng, đã chuẩn hoá** (mảng, `start_ms`/`end_ms`).

    Dạng 2 và 3 được gói vào một block duy nhất để phần còn lại của pipeline xử lý y hệt.
    """
    # ---- dạng 1: có blocks ----
    if isinstance(raw, dict) and "blocks" in raw:
        meeting_id = raw.get("meeting_id")
        blocks = [
            Block(
                id=b["block_id"],
                header=b.get("header", b["block_id"]),
                start_ms=int(b["start_ms"]),
                end_ms=int(b["end_ms"]),
                segments=[_segment(s, b["block_id"]) for s in b["segments"]],
            )
            for b in raw["blocks"]
        ]
        return Transcript(
            source_type="meeting" if meeting_id else "audio_job",
            source_id=meeting_id or raw.get("job_id"),
            title=raw.get("title", default_title),
            total_duration_sec=int(raw.get("total_duration_sec", 0)),
            blocks=blocks,
        )

    # ---- dạng 2 & 3: mảng phẳng ----
    items = raw["segments"] if isinstance(raw, dict) else raw
    segments = [_segment(it, "B1", index=i) for i, it in enumerate(items)]
    end = segments[-1].end_ms if segments else 0
    return Transcript(
        source_type="audio_job",
        source_id=None,
        title=default_title,
        total_duration_sec=end // 1000,
        blocks=[Block(id="B1", header="Toàn bộ", start_ms=0, end_ms=end, segments=segments)],
    )


def _segment(it: dict, block_id: str, index: int | None = None) -> Segment:
    if "start_ms" in it:
        start_ms, end_ms = int(it["start_ms"]), int(it["end_ms"])
    else:  # đầu ra thô của STT: giây + độ dài
        start_ms = round(float(it["start"]) * 1000)
        end_ms = start_ms + round(float(it["duration"]) * 1000)
    return Segment(
        id=it.get("id") or f"S{index}",
        start_ms=start_ms,
        end_ms=end_ms,
        text_raw=(it.get("text_raw") or it.get("text", "")).strip(),
        text_cleaned=(it.get("text_cleaned") or "").strip(),
        speaker_label=it.get("speaker_label") or None,
        speaker_user_id=it.get("speaker_user_id") or None,
        block_id=block_id,
        confidence=(
            float(it["confidence"]) if it.get("confidence") is not None else None
        ),
        words=it.get("words") or None,
        text_cleaned_by=it.get("text_cleaned_by") or None,
    )


def dump_transcript(tr: Transcript) -> dict:
    """Xuất ra ĐÚNG hình dạng đầu vào, chỉ khác là `text_cleaned` đã được điền.

    Vì sao phải giữ nguyên hình dạng: file JSON này là bản thay thế của dòng DB khi chạy thử
    từng agent riêng lẻ. Nếu nó rụng mất `speaker_label`/`meeting_id` thì agent sau (Analyst,
    Critic) đọc vào sẽ thiếu thông tin — và phải đi đọc lại file gốc, tức là hai nguồn sự thật.

    Nhờ đầu ra trùng hình dạng đầu vào, các agent nối được thành chuỗi:
        test.json -> Curator -> curator.json -> Analyst -> analyst.json -> Critic
    """
    key = "meeting_id" if tr.source_type == "meeting" else "job_id"
    return {
        key: tr.source_id,
        "title": tr.title,
        "total_duration_sec": tr.total_duration_sec,
        "blocks": [
            {
                "block_id": b.id,
                "header": b.header,
                "start_ms": b.start_ms,
                "end_ms": b.end_ms,
                "segments": [
                    {
                        "id": s.id,
                        "start_ms": s.start_ms,
                        "end_ms": s.end_ms,
                        "text_raw": s.text_raw,
                        "text_cleaned": s.text_cleaned,
                        "speaker_label": s.speaker_label,
                        "speaker_user_id": s.speaker_user_id,
                        "confidence": s.confidence,
                    }
                    for s in b.segments
                ],
            }
            for b in tr.blocks
        ],
    }


# Giữ tên cũ cho script/notebook đã viết trước đó.
def load_tien_output(path: str | Path) -> list[Segment]:
    return load_transcript(path).segments


# ---------------------------------------------------------------------------
# Cầu nối: output PHẲNG thật của Tiến -> schema chuẩn (có `blocks`)
# ---------------------------------------------------------------------------


def _dong_block(idx: int, segs: list[dict], block_ms: int, total_ms: int) -> dict:
    """Đóng 1 block với biên NOMINAL (mốc tròn theo `block_ms`), không lấy từ segment thật.

    Header dạng "[00:00 - 07:30]" chỉ đẹp khi biên là mốc tròn (0, 450000, 900000...) —
    giống hệt quy ước trong `data/mock/test.json`. Segment cuối trong block có thể kết thúc
    trễ hơn `end_ms` một chút vì KHÔNG bao giờ cắt đôi một câu (xem `to_meeting_format`).
    """
    start_ms = idx * block_ms
    end_ms = min((idx + 1) * block_ms, total_ms) if total_ms else (idx + 1) * block_ms
    return {
        "block_id": f"B{idx + 1}",
        "header": f"Block {idx + 1} [{ms_to_mmss(start_ms)} - {ms_to_mmss(end_ms)}]",
        "start_ms": start_ms,
        "end_ms": end_ms,
        "segments": segs,
    }


def to_meeting_format(
    items: list[dict],
    *,
    title: str,
    job_id: str | None = None,
    meeting_id: str | None = None,
    total_duration_sec: int | float | None = None,
    block_minutes: float = 7.5,
) -> dict:
    """Bọc output PHẲNG thật của Tiến thành schema chuẩn mà `load_transcript()`/pipeline cần.

    Tiến's STT hiện xuất ra (`TranscriptSegment.to_dict()` trong `src/services/transcription.py`):

        [{"text": "...", "start": 24.5, "duration": 6.44}, ...]

    — không có `id`, không quy đổi ms, không có `blocks`, không có `job_id`/`meeting_id`.
    `load_transcript()` VẪN đọc được dạng này (gói cả file vào 1 block giả `B1`), nhưng làm
    vậy thì mất tác dụng của:
      - Curator chia lô theo ranh giới block thật (ít hại — vẫn cắt lô 8 đoạn đúng bên trong).
      - Highlighter map-per-block (HẠI THẬT — 1 block = phải đọc nguyên giờ họp trong 1 lần
        gọi LLM, đúng vấn đề "Lost in the Middle" đã đo và sửa. Xem `nodes/highlighter.py`).
      - Ràng buộc "từ/đến phải cùng 1 block" của Highlighter mất tác dụng chặn khoảng quá dài.

    ĐÂY LÀ GIẢI PHÁP TẠM — chia block theo MỐC THỜI GIAN CỐ ĐỊNH (`block_minutes`), KHÔNG phải
    theo khoảng lặng thật (Tiến đang làm phần đó). Một segment KHÔNG bao giờ bị cắt đôi giữa
    hai block — nó thuộc về block chứa mốc `start_ms` của chính nó, nên block cuối có thể lệch
    vài giây so với biên lý thuyết. Khi Tiến bàn giao block cắt theo khoảng lặng thật, chỉ cần
    thay bước chia block ở đây bằng dữ liệu thật của anh ấy — phần còn lại (sinh `id`, quy đổi
    ms, bọc `job_id`/`meeting_id`) vẫn dùng nguyên.

    `job_id`/`meeting_id`: đúng một trong hai, giống ràng buộc `CHECK` ở bảng
    `transcript_segments` (xem `alembic/versions/..._transcript_segments_meeting_source.py`).
    Không truyền cái nào thì tự sinh `job_id` ngẫu nhiên (đúng use case MP3 upload — module 5.1).

    `speaker_label`/`speaker_user_id`: giữ nguyên nếu `items` đã có (trường hợp ghép với dữ
    liệu LiveKit của Quân sau này), để trống thì `None` — đúng thiết kế NULL với MP3 đơn.
    """
    if job_id and meeting_id:
        raise ValueError("chỉ truyền MỘT trong job_id/meeting_id, không phải cả hai")
    if not job_id and not meeting_id:
        job_id = str(uuid.uuid4())

    segs: list[dict] = []
    for i, it in enumerate(items):
        start_ms = round(float(it["start"]) * 1000)
        end_ms = start_ms + round(float(it.get("duration", 0)) * 1000)
        segs.append(
            {
                "id": it.get("id") or f"S{i}",
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text_raw": (it.get("text") or it.get("text_raw") or "").strip(),
                # Đọc lại nếu nguồn đã cung cấp sẵn (vd Curator NỀN đã chạy ở End Meeting) —
                # trước đây hằng "" bất kể input, buộc downstream luôn nghĩ transcript chưa
                # qua Curator dù `items[i]["text_cleaned"]` đã có giá trị thật.
                "text_cleaned": (it.get("text_cleaned") or "").strip(),
                "speaker_label": it.get("speaker_label"),
                "speaker_user_id": it.get("speaker_user_id"),
                "confidence": it.get("confidence"),
                "words": it.get("words"),
                "text_cleaned_by": it.get("text_cleaned_by"),
            }
        )

    total_ms = (
        int(float(total_duration_sec) * 1000)
        if total_duration_sec
        else (segs[-1]["end_ms"] if segs else 0)
    )
    block_ms = max(1, int(block_minutes * 60_000))

    blocks: list[dict] = []
    cur: list[dict] = []
    cur_idx: int | None = None
    for s in segs:
        idx = s["start_ms"] // block_ms
        if cur and idx != cur_idx:
            blocks.append(_dong_block(cur_idx, cur, block_ms, total_ms))
            cur = []
        cur_idx = idx
        cur.append(s)
    if cur:
        blocks.append(_dong_block(cur_idx, cur, block_ms, total_ms))

    payload = {
        "title": title,
        "total_duration_sec": round(total_ms / 1000),
        "blocks": blocks,
    }
    return {"meeting_id": meeting_id, **payload} if meeting_id else {"job_id": job_id, **payload}
