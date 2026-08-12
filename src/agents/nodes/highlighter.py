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

    from_segment_id: str = Field(description="Mã đoạn bắt đầu, ví dụ S45")
    to_segment_id: str = Field(description="Mã đoạn kết thúc; trùng from nếu chỉ 1 đoạn")
    label: str = Field(description="Nhãn ngắn 2-5 từ, hiện như tên chương trên trình phát")
    importance: int = Field(description="Độ quan trọng 1-5, 5 là đáng nghe nhất", ge=1, le=5)


class HighlightPicks(BaseModel):
    picks: list[HighlightPick] = Field(description="Các khoảng đáng nghe, không trùng lặp")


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
    y = "\n".join(f"- {it.content}" for it in summary.items)
    return (
        "=== CÁC Ý ĐÃ RÚT RA (tham khảo để biết chỗ nào quan trọng, "
        "KHÔNG bắt buộc mỗi ý một highlight) ===\n" + y + "\n"
    )


def _to_highlights(
    picks: list[HighlightPick], segments: list[Segment], ngan_sach_ms: int
) -> tuple[list[Highlight], list[str]]:
    """Kiểm tra, quy đổi sang mốc thời gian, gộp chồng lấn, cắt theo ngân sách."""
    thu_tu = {s.id: i for i, s in enumerate(segments)}
    by_id = {s.id: s for s in segments}
    canh_bao: list[str] = []
    tho: list[tuple[int, int, str, int, list[str]]] = []

    for p in picks:
        a, b = by_id.get(p.from_segment_id), by_id.get(p.to_segment_id)
        if a is None or b is None:
            canh_bao.append(f"mã đoạn không có thật: {p.from_segment_id}→{p.to_segment_id}")
            continue
        if thu_tu[a.id] > thu_tu[b.id]:
            a, b = b, a  # LLM đảo thứ tự -> sửa im lặng
        if a.block_id != b.block_id:
            canh_bao.append(f"khoảng {a.id}→{b.id} vắt qua 2 block, bỏ")
            continue
        nam_trong = segments[thu_tu[a.id] : thu_tu[b.id] + 1]
        tho.append(
            (
                max(0, a.start_ms - PAD_MS),
                b.end_ms + PAD_MS,
                p.label.strip(),
                p.importance,
                [s.id for s in nam_trong],
            )
        )

    # Gộp các khoảng chồng lấn / liền kề (theo thời gian)
    tho.sort(key=lambda x: x[0])
    gop: list[list] = []
    for start, end, label, imp, ids in tho:
        if gop and start <= gop[-1][1]:
            truoc = gop[-1]
            truoc[1] = max(truoc[1], end)
            truoc[3] = max(truoc[3], imp)
            truoc[4] = sorted(set(truoc[4] + ids), key=lambda i: thu_tu[i])
            if label not in truoc[2]:
                truoc[2] = f"{truoc[2]}; {label}"
            canh_bao.append(f"gộp 2 khoảng chồng lấn tại {label}")
        else:
            gop.append([start, end, label, imp, ids])

    # Cắt theo ngân sách: giữ khoảng quan trọng nhất trước
    gop.sort(key=lambda x: (-x[3], x[0]))
    giu, tong = [], 0
    for g in gop:
        d = g[1] - g[0]
        if tong + d > ngan_sach_ms and giu:
            canh_bao.append(f"bỏ '{g[2]}' vì vượt ngân sách thời lượng")
            continue
        giu.append(g)
        tong += d

    # Bản highlight cuối phát theo DÒNG THỜI GIAN, không theo độ quan trọng
    giu.sort(key=lambda x: x[0])
    return [
        Highlight(
            order_index=i,
            start_ms=g[0],
            end_ms=g[1],
            label=g[2],
            importance=g[3],
            segment_ids=g[4],
        )
        for i, g in enumerate(giu)
    ], canh_bao


async def _chon_trong_block(
    block: Block, summary: Summary, ngan_sach_block_ms: int, tong_phut: int
) -> list[HighlightPick]:
    """Chọn ứng viên trong MỘT block. Mỗi block ~2.500 token -> không dính Lost in the Middle."""
    llm = get_structured_llm(HighlightPicks, temperature=0.2)
    prompt = HIGHLIGHTER_PROMPT.format(
        ngan_sach_phut=round(ngan_sach_block_ms / 60_000, 1),
        tong_phut=tong_phut,
        tom_tat=_tom_tat_block(summary),
        transcript=as_blocked_transcript([block]),
    )
    try:
        kq: HighlightPicks = await llm.ainvoke(prompt)
        return kq.picks
    except Exception as exc:
        logger.warning("Highlighter lỗi ở block %s: %s", block.id, exc)
        return []


async def pick_highlights(
    summary: Summary, segments: list[Segment], blocks: list[Block], total_duration_sec: int = 0
) -> tuple[list[Highlight], list[str]]:
    """MAP theo block (song song) -> REDUCE bằng Python (xếp hạng + cắt ngân sách).

    Bước reduce không gọi LLM: nó chỉ nhận danh sách ứng viên, không đọc lại transcript.
    """
    if not segments:
        return [], []

    tong_ms = (total_duration_sec * 1000) or (segments[-1].end_ms - segments[0].start_ms)
    ngan_sach = int(min(max(tong_ms * MAX_TY_LE, MIN_TONG_MS), MAX_TONG_MS))
    tong_phut = round(tong_ms / 60_000)

    # Ngân sách mỗi block rộng hơn phần chia đều, để block "đắt" đề xuất được nhiều ứng viên;
    # bước reduce mới cắt xuống theo ngân sách tổng.
    ns_block = int(ngan_sach / max(1, len(blocks)) * 1.5)

    sem = asyncio.Semaphore(MAX_CONCURRENCY)

    async def run(b: Block) -> list[HighlightPick]:
        async with sem:
            return await _chon_trong_block(b, summary, ns_block, tong_phut)

    theo_block = await asyncio.gather(*(run(b) for b in blocks))
    picks = [p for nhom in theo_block for p in nhom]
    if not picks:
        return [], ["Highlighter không chọn được đoạn nào"]

    return _to_highlights(picks, segments, ngan_sach)


def pick_highlights_sync(
    summary: Summary, segments: list[Segment], blocks: list[Block], total_duration_sec: int = 0
) -> tuple[list[Highlight], list[str]]:
    return asyncio.run(pick_highlights(summary, segments, blocks, total_duration_sec))


def ffmpeg_command(highlights: list[Highlight], src: str, out: str) -> str:
    """Lệnh ffmpeg cắt + ghép các đoạn thành một file highlight duy nhất.

    Dùng filter_complex thay vì cắt nhiều lần rồi concat: một lần đọc file, một lần ghi.
    """
    if not highlights:
        return ""
    parts, nhan = [], []
    for i, h in enumerate(highlights):
        parts.append(
            f"[0:a]atrim=start={h.start_ms / 1000:.2f}:end={h.end_ms / 1000:.2f},"
            f"asetpts=PTS-STARTPTS[a{i}]"
        )
        nhan.append(f"[a{i}]")
    fil = ";".join(parts) + f";{''.join(nhan)}concat=n={len(highlights)}:v=0:a=1[out]"
    return f'ffmpeg -i "{src}" -filter_complex "{fil}" -map "[out]" -c:a libmp3lame -q:a 5 "{out}"'
