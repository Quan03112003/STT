"""Agent ANALYST — tóm tắt cuộc họp, mỗi ý BẮT BUỘC chỉ được ra nguồn.

Đầu vào : list[Segment] đã qua Curator (`text_cleaned`)
Đầu ra  : `Summary` = overview + danh sách ý, mỗi ý kèm `evidence`

ĐIỂM KHÁC BIỆT SO VỚI TÓM TẮT THÔNG THƯỜNG:
`evidence` là trường BẮT BUỘC ở tầng schema — LLM không thể trả về một ý mà không chỉ ra
nó đến từ đoạn nào. Ép ở schema mạnh hơn ép ở prompt rất nhiều.

RANH GIỚI VỚI CRITIC (chưa làm):
Analyst chỉ kiểm tra `segment_id` có TỒN TẠI không — mã đoạn bịa thì trích dẫn vô dụng.
Việc đối chiếu `quote` với text gốc và kiểm tra ngữ nghĩa là của Critic, không làm ở đây.
"""

from __future__ import annotations

import asyncio
import logging

from pydantic import BaseModel, Field

from src.agents.formatting import Block, Segment, as_blocked_transcript, as_numbered_transcript
from src.services.llm import ainvoke_ket_qua, get_structured_llm

logger = logging.getLogger(__name__)

# Transcript dài hơn ngưỡng này thì chia cửa sổ, tóm tắt từng phần rồi gộp (map-reduce).
# ~12.000 ký tự ≈ 40-50 phút nói chuyện.
LONG_TRANSCRIPT_CHARS = 12_000
WINDOW_CHARS = 9_000


class Evidence(BaseModel):
    segment_id: str = Field(description="Mã đoạn gốc, đúng dạng trong transcript, ví dụ S12")
    quote: str = Field(description="Trích NGUYÊN VĂN câu trong đoạn đó, không diễn giải lại")


class SummaryItem(BaseModel):
    topic: str = Field(description="Chủ đề ngắn gọn 2-4 từ, để nhóm các ý cùng loại")
    content: str = Field(description="Nội dung ý, 1 câu, tự đứng được khi đọc riêng")
    evidence: list[Evidence] = Field(description="Ít nhất 1 đoạn làm bằng chứng cho ý này")


class BlockTopic(BaseModel):
    block_id: str = Field(description="Mã block đúng như trong transcript, ví dụ B2")
    topics: str = Field(
        description=(
            "Các chủ đề được bàn trong block này, ngăn cách bằng dấu chấm phẩy. "
            "Block cắt theo THỜI GIAN nên thường chứa nhiều chủ đề — liệt kê đủ, "
            "đừng ép về một nhãn duy nhất."
        )
    )


class Summary(BaseModel):
    overview: str = Field(description="Tóm tắt tổng quan 3-5 câu về toàn bộ cuộc họp")
    block_topics: list[BlockTopic] = Field(
        default_factory=list,
        description="Chủ đề của từng block, đủ tất cả block có trong transcript",
    )
    items: list[SummaryItem] = Field(description="Các ý chính, mỗi ý kèm bằng chứng")


ANALYST_PROMPT = """Bạn là thư ký cuộc họp. Đọc transcript dưới đây và tóm tắt lại.

Mỗi đoạn transcript có dạng: [Mã đoạn | mốc thời gian] nội dung

CHỈ ĐƯA VÀO TÓM TẮT những nội dung thuộc các nhóm sau:
- Quyết định đã chốt, kết luận cuối cùng
- Việc được giao: ai làm, hạn khi nào
- Số liệu quan trọng: ngân sách, chỉ số, ngày tháng
- Vấn đề / rủi ro được nêu và hướng xử lý
- Thay đổi so với kế hoạch trước

LOẠI BỎ HOÀN TOÀN:
- Chào hỏi, cảm ơn, xã giao, kết thúc buổi họp
- Nói đùa, chuyện ngoài lề
- Câu đệm, ấp úng, nội dung lặp lại
- Thảo luận vòng vo chưa đi đến kết luận (chỉ giữ kết luận, nếu có)

QUY TẮC BẰNG CHỨNG — quan trọng nhất, không được vi phạm:
1. MỖI ý phải kèm ít nhất một `evidence`.
2. `segment_id` phải là mã đoạn CÓ THẬT trong transcript bên dưới. Tuyệt đối không bịa mã.
3. `quote` phải là chuỗi trích NGUYÊN VĂN từ đúng đoạn đó — sao chép y hệt, không sửa chữ,
   không diễn giải lại, không ghép câu từ hai đoạn.
4. Một ý rút ra từ nhiều đoạn thì liệt kê nhiều `evidence`.
5. Nếu một nội dung KHÔNG chỉ được ra đoạn nào làm bằng chứng thì ĐỪNG đưa nó vào tóm tắt.

`content` phải tự đứng được khi đọc riêng, tách khỏi các ý khác:
  ✗ "Anh ấy đồng ý với đề xuất đó"      (đọc riêng không hiểu ai, đề xuất gì)
  ✓ "Nhóm chốt dùng DeepSeek thay OpenRouter vì đã có khoá và rẻ hơn"

CHỦ ĐỀ TỪNG BLOCK (`block_topics`):
Transcript được chia sẵn thành các block theo MỐC THỜI GIAN (mỗi block ~7-8 phút), KHÔNG phải
theo chủ đề. Một block thường chứa nhiều chủ đề, và một chủ đề có thể trải qua nhiều block.
Với MỖI block, ghi lại các chủ đề được bàn trong đó, ngăn cách bằng dấu chấm phẩy.
Đừng ép một block về một nhãn duy nhất nếu nó thật sự bàn nhiều việc.
Phần này giúp bước kiểm chứng phía sau hiểu ngữ cảnh của từng đoạn.

Giữ nguyên ngôn ngữ của transcript (tiếng Việt).

=== TRANSCRIPT ===
{transcript}"""


REDUCE_PROMPT = """Dưới đây là các bản tóm tắt từng phần của MỘT cuộc họp dài, theo thứ tự thời gian.
Hãy gộp lại thành một bản tóm tắt duy nhất.

- Gộp các ý trùng lặp thành một, giữ lại đầy đủ `evidence` của cả hai.
- Cùng một chủ đề mà phần sau chốt khác phần trước thì lấy theo PHẦN SAU (kết luận muộn hơn thắng).
- GIỮ NGUYÊN `segment_id` và `quote` — tuyệt đối không sửa, không bịa thêm mã đoạn mới.
- `overview` viết lại cho cả cuộc họp, 3-5 câu.

=== CÁC BẢN TÓM TẮT TỪNG PHẦN ===
{parts}"""


def _validate_evidence(summary: Summary, segments: list[Segment]) -> tuple[Summary, list[str]]:
    """Bỏ evidence trỏ tới mã đoạn không tồn tại; bỏ luôn ý nào mất sạch bằng chứng.

    Đây là kiểm tra CẤU TRÚC, không phải kiểm tra ngữ nghĩa — mã đoạn bịa thì trích dẫn
    không bấm vào được, nên phải loại ngay. Còn `quote` có khớp text gốc không, và đoạn đó
    có thật sự nói điều đó không, là việc của Critic.
    """
    hop_le = {s.id for s in segments}
    canh_bao: list[str] = []
    giu_lai: list[SummaryItem] = []

    for item in summary.items:
        tot = [e for e in item.evidence if e.segment_id in hop_le]
        bia = [e.segment_id for e in item.evidence if e.segment_id not in hop_le]
        if bia:
            canh_bao.append(f"mã đoạn không có thật: {bia} (ý: {item.content[:45]}…)")
        if tot:
            item.evidence = tot
            giu_lai.append(item)
        else:
            canh_bao.append(f"BỎ ý vì mất sạch bằng chứng: {item.content[:45]}…")

    summary.items = giu_lai
    return summary, canh_bao


async def _summarize_once(segments: list[Segment], blocks: list[Block] | None = None) -> Summary:
    """Có `blocks` thì dựng transcript kèm tiêu đề block để LLM sinh được `block_topics`."""
    llm = get_structured_llm(Summary, temperature=0.2)
    text = as_blocked_transcript(blocks) if blocks else as_numbered_transcript(segments)
    # Trước đây gọi thẳng llm.ainvoke() không có try/except lẫn kiểm tra None — bất kỳ lỗi
    # mạng thoáng qua hay lần LLM trả lời sai định dạng nào cũng sập cả pipeline ngay lập
    # tức. Không có "tóm tắt một nửa" hợp lý ở Analyst nên vẫn để lỗi bay lên sau khi thử
    # lại, nhưng giờ có MỘT lần thử lại trước khi bỏ cuộc.
    return await ainvoke_ket_qua(llm, ANALYST_PROMPT.format(transcript=text), ten="Analyst")


def _windows(segments: list[Segment]) -> list[list[Segment]]:
    """Chia theo số ký tự, cắt tại ranh giới đoạn để không vỡ mã đoạn."""
    out, cur, size = [], [], 0
    for s in segments:
        n = len(s.text) + 20
        if cur and size + n > WINDOW_CHARS:
            out.append(cur)
            cur, size = [], 0
        cur.append(s)
        size += n
    if cur:
        out.append(cur)
    return out


async def analyze(
    segments: list[Segment], blocks: list[Block] | None = None
) -> tuple[Summary, list[str]]:
    """Tóm tắt transcript. Trả về (Summary, danh sách cảnh báo)."""
    if not segments:
        return Summary(overview="", items=[]), []

    tong = sum(len(s.text) for s in segments)

    if tong <= LONG_TRANSCRIPT_CHARS:
        summary = await _summarize_once(segments, blocks)
    else:
        # Map: tóm tắt từng cửa sổ song song
        cua_so = _windows(segments)
        logger.info("Transcript dài %d ký tự — chia %d cửa sổ", tong, len(cua_so))
        phan = await asyncio.gather(*(_summarize_once(w) for w in cua_so))
        # Reduce: gộp lại
        parts = "\n\n".join(
            f"--- Phần {i} ---\n{p.model_dump_json(indent=2)}" for i, p in enumerate(phan, 1)
        )
        llm = get_structured_llm(Summary, temperature=0.2)
        summary = await ainvoke_ket_qua(llm, REDUCE_PROMPT.format(parts=parts), ten="Analyst (reduce)")

    summary, canh_bao = _validate_evidence(summary, segments)

    # Bỏ block_topics trỏ tới block không tồn tại
    if blocks:
        hop_le = {b.id for b in blocks}
        bo = [bt.block_id for bt in summary.block_topics if bt.block_id not in hop_le]
        if bo:
            canh_bao.append(f"block_topics trỏ tới block không có thật: {bo}")
            summary.block_topics = [bt for bt in summary.block_topics if bt.block_id in hop_le]
        thieu = hop_le - {bt.block_id for bt in summary.block_topics}
        if thieu:
            canh_bao.append(f"block_topics thiếu block: {sorted(thieu)}")

    return summary, canh_bao


def analyze_sync(
    segments: list[Segment], blocks: list[Block] | None = None
) -> tuple[Summary, list[str]]:
    return asyncio.run(analyze(segments, blocks))
