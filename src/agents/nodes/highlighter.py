"""Agent HIGHLIGHTER — chọn các đoạn ĐÁNG NGHE LẠI trong file gốc.

Đầu vào : `Summary` đã qua Critic + `list[Segment]`
Đầu ra  : `list[Highlight]` -> ghi vào bảng `audio_highlights`, rồi ffmpeg cắt file gốc

ĐÂY LÀ "TÓM TẮT DẠNG GIỌNG NÓI" theo `.claude/claude.md` §5.1 — một trong hai đầu ra bắt
buộc của module. KHÔNG dùng TTS đọc lại bản tóm tắt:

    Cắt từ file gốc            | Tổng hợp giọng TTS
    ---------------------------|---------------------------
    Nghe giọng thật, đúng ngữ  | Giọng máy đều đều
    điệu của người nói         |
    Tin tuyệt đối — lời nói    | Phụ thuộc bản tóm tắt có
    thật                       | đúng không -> sai chồng sai
    ffmpeg cắt, ~0 đồng        | Tốn API TTS

KHÁC ANALYST Ở ĐIỂM NÀO
Analyst rút ra Ý (đọc bằng mắt). Highlighter chọn KHOẢNH KHẮC (nghe bằng tai). Hai thứ không
trùng nhau: một quyết định quan trọng có thể được nói bằng giọng đều đều không đáng nghe,
còn một đoạn tranh luận nảy lửa lại đáng nghe dù kết luận đã nằm trong bản tóm tắt chữ.

CHỌN THEO KHOẢNG, KHÔNG THEO ĐOẠN LẺ
Highlight phải nghe được ĐỘC LẬP. Một câu trả lời tách khỏi câu hỏi thì nghe không hiểu, nên
LLM chọn `from_segment_id` -> `to_segment_id` chứ không chọn từng đoạn rời.

CHỌN THEO TỪNG BLOCK, KHÔNG ĐỌC CẢ CUỘC HỌP MỘT LẦN
Đã đo: cuộc họp 60 phút = ~600 đoạn = ~18.600 token nếu nhét hết vào một prompt. Vẫn nằm
trong context của DeepSeek nên KHÔNG tràn, nhưng dính "Lost in the Middle" — model chú ý
kém phần giữa, kết quả là chọn dồn highlight ở đầu và cuối cuộc họp, bỏ sót đoạn giữa.

Nên chọn theo từng block (~75 đoạn ≈ 2.500 token), chạy song song, rồi mới xếp hạng và cắt
theo ngân sách ở bước gộp. Bước gộp KHÔNG cần đọc lại transcript — nó chỉ xử lý danh sách
ứng viên, nên gần như miễn phí.
"""

from __future__ import annotations

import asyncio
import logging

from pydantic import BaseModel, Field

from src.agents.formatting import Block, Segment, as_blocked_transcript
from src.agents.nodes.analyst import Summary
from src.services.agent_telemetry_service import invoke_agent_llm
from src.services.llm import get_structured_llm

logger = logging.getLogger(__name__)

# Nới biên mỗi đầu để không cắt cụt âm đầu/âm cuối của câu.
PAD_MS = 400

# Tổng thời lượng bản highlight tối đa, tính theo % file gốc.
MAX_TY_LE = 0.12

# Số block chạy song song — đủ nhanh mà không đụng rate limit.
MAX_CONCURRENCY = 4

# Trần cứng khi file quá ngắn/quá dài.
MIN_TONG_MS = 30_000
MAX_TONG_MS = 8 * 60_000


class HighlightPick(BaseModel):
    """LLM chọn một KHOẢNG đoạn, không phải một đoạn lẻ."""

    from_segment_id: str = Field(
        description="Mã đoạn bắt đầu, ví dụ S45"
    )

    to_segment_id: str = Field(
        description="Mã đoạn kết thúc; trùng from nếu chỉ 1 đoạn"
    )

    label: str = Field(
        description="Nhãn ngắn 2-5 từ, hiện như tên chương trên trình phát"
    )

    importance: int = Field(
        description="Độ quan trọng 1-5, 5 là đáng nghe nhất",
        ge=1,
        le=5,
    )


class HighlightPicks(BaseModel):
    picks: list[HighlightPick] = Field(
        description="Các khoảng đáng nghe, không trùng lặp"
    )


class Highlight(BaseModel):
    """Kết quả cuối — ánh xạ 1-1 với một dòng `audio_highlights`."""

    order_index: int
    start_ms: int
    end_ms: int
    label: str
    importance: int
    segment_ids: list[str]

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


HIGHLIGHTER_PROMPT = """Bạn đang dựng bản GHI ÂM RÚT GỌN của một cuộc họp — người nghe sẽ mở
lên nghe trong lúc đi đường, không đọc chữ.

Nhiệm vụ: chọn những KHOẢNG đáng nghe lại nhất từ transcript dưới đây.

ĐÁNG NGHE:
- Khoảnh khắc chốt một quyết định (nghe được cả câu hỏi lẫn câu chốt)
- Ai nhận việc gì, hạn khi nào — nói bằng chính giọng người đó
- Con số quan trọng được nêu ra
- Vấn đề / rủi ro được cảnh báo
- Chỗ có bất đồng rồi đi tới thống nhất

KHÔNG ĐÁNG NGHE:
- Chào hỏi, cảm ơn, kết thúc buổi
- Chuyện ngoài lề, nói đùa
- Thông tin đọc chữ là đủ, nghe không thêm gì

QUY TẮC CHỌN KHOẢNG — quan trọng nhất:
1. Mỗi khoảng phải nghe ĐỘC LẬP mà vẫn hiểu. Câu trả lời tách khỏi câu hỏi thì vô nghĩa —
   hãy lấy từ câu hỏi (`from_segment_id`) đến câu chốt (`to_segment_id`).
2. `from_segment_id` và `to_segment_id` phải là mã CÓ THẬT trong transcript, và phải cùng
   một block. Tuyệt đối không bịa mã.
3. `from` phải đứng TRƯỚC hoặc TRÙNG `to`.
4. Các khoảng KHÔNG được chồng lấn nhau.
5. Thà chọn ít mà đắt còn hơn chọn nhiều mà loãng. Tổng thời lượng nên dưới {ngan_sach_phut}
   phút — cả cuộc họp dài {tong_phut} phút.

`label` viết như tên chương trên trình phát nhạc: ngắn, gọi tên đúng việc.
Ví dụ: "Chốt hạn bàn giao", "Cảnh báo thiếu embedding", "Phân công triển khai".

{tom_tat}

=== TRANSCRIPT ===
{transcript}"""


def _tom_tat_block(summary: Summary) -> str:
    """Đưa bản tóm tắt chữ vào prompt làm định hướng — nhưng không bắt bám sát."""
    if not summary.items:
        return ""

    y = "\n".join(
        f"- {it.content}"
        for it in summary.items
    )

    return (
        "=== CÁC Ý ĐÃ RÚT RA "
        "(tham khảo để biết chỗ nào quan trọng, "
        "KHÔNG bắt buộc mỗi ý một highlight) ===\n"
        + y
        + "\n"
    )


def _trim_highlight_to_budget(
    g: list,
    remaining_ms: int,
) -> list | None:
    """
    Cắt một highlight xuống đúng phần budget còn lại.

    g format:
        [
            start_ms,
            end_ms,
            label,
            importance,
            segment_ids
        ]

    Chỉ dùng khi candidate hiện tại dài hơn budget còn lại.
    """
    if remaining_ms <= 0:
        return None

    start = int(g[0])
    end = int(g[1])

    if end <= start:
        return None

    trimmed_end = min(
        end,
        start + remaining_ms,
    )

    if trimmed_end <= start:
        return None

    return [
        start,
        trimmed_end,
        g[2],
        g[3],
        g[4],
    ]


def _to_highlights(
    picks: list[HighlightPick],
    segments: list[Segment],
    ngan_sach_ms: int,
) -> tuple[list[Highlight], list[str]]:
    """
    Kiểm tra, quy đổi sang mốc thời gian, gộp chồng lấn,
    rồi enforce ngân sách cuối cùng.

    Invariant:
        tổng duration output <= ngan_sach_ms
    """
    thu_tu = {
        s.id: i
        for i, s in enumerate(segments)
    }

    by_id = {
        s.id: s
        for s in segments
    }

    canh_bao: list[str] = []

    tho: list[
        tuple[
            int,
            int,
            str,
            int,
            list[str],
        ]
    ] = []

    # ========================================================
    # 1. VALIDATE PICKS + MAP SEGMENT -> TIME RANGE
    # ========================================================

    for p in picks:
        a = by_id.get(
            p.from_segment_id
        )

        b = by_id.get(
            p.to_segment_id
        )

        if a is None or b is None:
            canh_bao.append(
                "mã đoạn không có thật: "
                f"{p.from_segment_id}"
                f"→{p.to_segment_id}"
            )
            continue

        if thu_tu[a.id] > thu_tu[b.id]:
            # LLM đảo thứ tự -> sửa im lặng.
            a, b = b, a

        if a.block_id != b.block_id:
            canh_bao.append(
                f"khoảng {a.id}→{b.id} "
                "vắt qua 2 block, bỏ"
            )
            continue

        nam_trong = segments[
            thu_tu[a.id]:
            thu_tu[b.id] + 1
        ]

        start_ms = max(
            0,
            a.start_ms - PAD_MS,
        )

        end_ms = (
            b.end_ms
            + PAD_MS
        )

        if end_ms <= start_ms:
            canh_bao.append(
                f"khoảng {a.id}→{b.id} "
                "có duration không hợp lệ"
            )
            continue

        tho.append(
            (
                start_ms,
                end_ms,
                p.label.strip(),
                p.importance,
                [
                    s.id
                    for s in nam_trong
                ],
            )
        )

    # ========================================================
    # 2. MERGE OVERLAPPING / ADJACENT RANGES
    # ========================================================

    tho.sort(
        key=lambda x: x[0]
    )

    gop: list[list] = []

    for (
        start,
        end,
        label,
        imp,
        ids,
    ) in tho:

        if (
            gop
            and start <= gop[-1][1]
        ):
            truoc = gop[-1]

            truoc[1] = max(
                truoc[1],
                end,
            )

            truoc[3] = max(
                truoc[3],
                imp,
            )

            truoc[4] = sorted(
                set(
                    truoc[4]
                    + ids
                ),
                key=lambda i: thu_tu[i],
            )

            if (
                label
                and label not in truoc[2]
            ):
                truoc[2] = (
                    f"{truoc[2]}; "
                    f"{label}"
                )

            canh_bao.append(
                "gộp 2 khoảng "
                f"chồng lấn tại {label}"
            )

        else:
            gop.append(
                [
                    start,
                    end,
                    label,
                    imp,
                    ids,
                ]
            )

    # ========================================================
    # 3. ENFORCE BUDGET
    # ========================================================

    # Ưu tiên importance cao hơn.
    # Nếu cùng importance thì đoạn xảy ra sớm hơn đứng trước.
    gop.sort(
        key=lambda x: (
            -x[3],
            x[0],
        )
    )

    giu: list[list] = []

    tong = 0

    for g in gop:
        start = int(g[0])
        end = int(g[1])
        label = str(g[2])

        duration = max(
            0,
            end - start,
        )

        if duration <= 0:
            canh_bao.append(
                f"bỏ '{label}' vì "
                "duration không hợp lệ"
            )
            continue

        remaining = (
            ngan_sach_ms
            - tong
        )

        # Budget đã hết.
        if remaining <= 0:
            canh_bao.append(
                f"bỏ '{label}' vì "
                "đã dùng hết ngân sách "
                "thời lượng"
            )
            continue

        # Candidate nằm hoàn toàn trong budget.
        if duration <= remaining:
            giu.append(g)

            tong += duration

            continue

        # Candidate dài hơn budget còn lại.
        #
        # Nếu chưa giữ được highlight nào,
        # vẫn cần trả ít nhất 1 đoạn có giá trị.
        # Nhưng đoạn đó BẮT BUỘC bị trim xuống
        # đúng budget.
        if not giu:
            trimmed = (
                _trim_highlight_to_budget(
                    g,
                    remaining,
                )
            )

            if trimmed is None:
                canh_bao.append(
                    f"bỏ '{label}' vì "
                    "không thể trim hợp lệ"
                )
                continue

            trimmed_duration = (
                trimmed[1]
                - trimmed[0]
            )

            giu.append(
                trimmed
            )

            tong += (
                trimmed_duration
            )

            canh_bao.append(
                f"cắt '{label}' "
                f"từ {duration}ms "
                f"xuống "
                f"{trimmed_duration}ms "
                "để tuân thủ ngân sách"
            )

            continue

        # Đã có highlight trước đó rồi:
        # không trim thêm một đoạn ngắn cuối cùng,
        # vì dễ làm mất semantic completeness.
        # Bỏ candidate sẽ an toàn hơn.
        canh_bao.append(
            f"bỏ '{label}' vì "
            "vượt ngân sách thời lượng "
            f"(còn {remaining}ms, "
            f"cần {duration}ms)"
        )

    # ========================================================
    # 4. HARD SAFETY INVARIANT
    # ========================================================

    tong_cuoi = sum(
        max(
            0,
            int(g[1]) - int(g[0]),
        )
        for g in giu
    )

    if tong_cuoi > ngan_sach_ms:
        raise RuntimeError(
            "Highlighter budget invariant violated: "
            f"selected={tong_cuoi}ms "
            f"> budget={ngan_sach_ms}ms"
        )

    # ========================================================
    # 5. PLAYBACK ORDER = CHRONOLOGICAL
    # ========================================================

    giu.sort(
        key=lambda x: x[0]
    )

    highlights = [
        Highlight(
            order_index=i,
            start_ms=int(g[0]),
            end_ms=int(g[1]),
            label=str(g[2]),
            importance=int(g[3]),
            segment_ids=list(g[4]),
        )
        for i, g in enumerate(giu)
    ]

    return (
        highlights,
        canh_bao,
    )


async def _chon_trong_block(
    block: Block,
    summary: Summary,
    ngan_sach_block_ms: int,
    tong_phut: int,
) -> list[HighlightPick]:
    """
    Chọn ứng viên trong MỘT block.

    Mỗi block ~2.500 token -> tránh Lost in the Middle.
    """
    llm = get_structured_llm(
        HighlightPicks,
        temperature=0.2,
    )

    prompt = HIGHLIGHTER_PROMPT.format(
        ngan_sach_phut=round(
            ngan_sach_block_ms
            / 60_000,
            1,
        ),
        tong_phut=tong_phut,
        tom_tat=_tom_tat_block(
            summary
        ),
        transcript=as_blocked_transcript(
            [block]
        ),
    )

    try:
        kq: HighlightPicks = await invoke_agent_llm(
            llm,
            prompt,
            agent_name="Highlighter",
        )

        return kq.picks

    except Exception as exc:
        logger.warning(
            "Highlighter lỗi ở block %s: %s",
            block.id,
            exc,
        )

        return []


async def pick_highlights(
    summary: Summary,
    segments: list[Segment],
    blocks: list[Block],
    total_duration_sec: int = 0,
) -> tuple[
    list[Highlight],
    list[str],
]:
    """
    MAP theo block (song song)
    -> REDUCE bằng Python
    -> enforce budget cứng.

    Bước reduce không gọi LLM.
    """
    if not segments:
        return [], []

    # ========================================================
    # TOTAL DURATION
    # ========================================================

    tong_ms = (
        total_duration_sec
        * 1000
    ) or (
        segments[-1].end_ms
        - segments[0].start_ms
    )

    if tong_ms <= 0:
        return (
            [],
            [
                "Highlighter: "
                "thời lượng nguồn không hợp lệ"
            ],
        )

    # ========================================================
    # GLOBAL BUDGET
    # ========================================================

    ngan_sach = int(
        min(
            max(
                tong_ms
                * MAX_TY_LE,
                MIN_TONG_MS,
            ),
            MAX_TONG_MS,
        )
    )

    tong_phut = round(
        tong_ms
        / 60_000
    )

    # ========================================================
    # BLOCK BUDGET
    # ========================================================

    # Block budget chỉ là gợi ý cho LLM.
    # Global budget ở _to_highlights mới là hard constraint.
    ns_block = int(
        ngan_sach
        / max(
            1,
            len(blocks),
        )
        * 1.5
    )

    sem = asyncio.Semaphore(
        MAX_CONCURRENCY
    )

    async def run(
        b: Block,
    ) -> list[HighlightPick]:
        async with sem:
            return await _chon_trong_block(
                b,
                summary,
                ns_block,
                tong_phut,
            )

    # ========================================================
    # MAP
    # ========================================================

    theo_block = await asyncio.gather(
        *(
            run(b)
            for b in blocks
        )
    )

    picks = [
        p
        for nhom in theo_block
        for p in nhom
    ]

    if not picks:
        return (
            [],
            [
                "Highlighter không "
                "chọn được đoạn nào"
            ],
        )

    # ========================================================
    # REDUCE + HARD BUDGET
    # ========================================================

    highlights, warnings = (
        _to_highlights(
            picks,
            segments,
            ngan_sach,
        )
    )

    selected_ms = sum(
        h.duration_ms
        for h in highlights
    )

    if selected_ms > ngan_sach:
        # Đây là invariant thứ hai ở boundary public.
        # Nếu xảy ra tức bug nội bộ, không phải lỗi model.
        raise RuntimeError(
            "Highlighter output vượt budget: "
            f"selected={selected_ms}ms, "
            f"budget={ngan_sach}ms"
        )

    logger.info(
        "Highlighter: selected=%dms "
        "budget=%dms usage=%.2f%%",
        selected_ms,
        ngan_sach,
        (
            selected_ms
            / ngan_sach
            * 100
            if ngan_sach
            else 0.0
        ),
    )

    return (
        highlights,
        warnings,
    )


def pick_highlights_sync(
    summary: Summary,
    segments: list[Segment],
    blocks: list[Block],
    total_duration_sec: int = 0,
) -> tuple[
    list[Highlight],
    list[str],
]:
    return asyncio.run(
        pick_highlights(
            summary,
            segments,
            blocks,
            total_duration_sec,
        )
    )


def ffmpeg_command(
    highlights: list[Highlight],
    src: str,
    out: str,
) -> str:
    """
    Lệnh ffmpeg cắt + ghép các đoạn
    thành một file highlight duy nhất.

    Dùng filter_complex thay vì cắt nhiều lần rồi concat:
    một lần đọc file, một lần ghi.
    """
    if not highlights:
        return ""

    parts: list[str] = []
    nhan: list[str] = []

    for i, h in enumerate(
        highlights
    ):
        parts.append(
            "[0:a]"
            f"atrim="
            f"start={h.start_ms / 1000:.2f}:"
            f"end={h.end_ms / 1000:.2f},"
            "asetpts=PTS-STARTPTS"
            f"[a{i}]"
        )

        nhan.append(
            f"[a{i}]"
        )

    fil = (
        ";".join(parts)
        + ";"
        + "".join(nhan)
        + f"concat=n={len(highlights)}:"
        "v=0:a=1[out]"
    )

    return (
        f'ffmpeg -i "{src}" '
        f'-filter_complex "{fil}" '
        f'-map "[out]" '
        f'-c:a libmp3lame '
        f'-q:a 5 "{out}"'
    )
