"""Agent CRITIC — kiểm chứng từng ý tóm tắt, chặn bịa đặt.

Đầu vào : `Summary` của Analyst + `list[Segment]` gốc
Đầu ra  : phán quyết cho từng ý, kèm `confidence` để ghi vào `summary_items.confidence`

BA TẦNG, xét lần lượt — hai tầng đầu MIỄN PHÍ:

    Tầng 1 — `segment_id` có tồn tại không?   (Python)  bịa mã đoạn -> trích dẫn bấm không được
    Tầng 2 — `quote` có nằm trong `text_cleaned` không?  (Python)  bịa lời -> loại
    Tầng 3 — đoạn đó có THẬT SỰ nói điều mà ý khẳng định không?  (LLM)

Tầng 3 đọc CẢ `text_cleaned` LẪN `text_raw`:
`text_cleaned` là thứ Analyst đã đọc, nên tầng 2 phải so với nó. Nhưng nếu Curator sửa sai
thì Analyst chép trung thực cái sai đó, tầng 2 vẫn khớp 100% và cho qua. Đưa `text_raw` vào
tầng 3 là để có cơ hội phát hiện.

⚠️ GIỚI HẠN ĐÃ ĐO — `curator_nghi_ngo` KHÔNG đáng tin với ca "chọn nhầm giữa hai tên có thật":

    text_raw     : "âu pừn rao tơ"      (người ta nói OpenRouter)
    text_cleaned : "OpenAI"             (Curator chọn sai)

Đã thử ba cách, cả ba đều KHÔNG bắt được ca này:
  1. Hỏi kèm trong prompt tầng 3          -> LLM bỏ qua câu hỏi phụ, phán "supported".
  2. So ngữ âm theo xếp hạng từ điển      -> báo nhầm 4/5 ca ĐÚNG ("django" gần "rân đơ"
                                             hơn "Render"; "sync" gần "đíp xích" hơn "DeepSeek").
  3. Một lần gọi LLM riêng chỉ hỏi câu đó -> 4/5; vẫn trượt đúng ca này vì hai tên chung
                                             tiền tố "Open", LLM tự hợp lý hoá.

Cách 3 CÓ bắt được sai lệch thô ("đốc cơ" -> Kubernetes), nên cờ này vẫn giữ — nhưng phải
hiểu nó là tín hiệu tham khảo, không phải hàng rào.

Cách kiểm soát THẬT cho lớp lỗi này là PHÒNG chứ không phải BẮT:
  - Giữ `data/glossary.txt` đầy đủ (thiếu "OpenRouter" mới sinh ra lỗi này ngay từ đầu);
  - Hiện `text_raw` cạnh trích dẫn trên UI để người dùng tự thấy;
  - Đo tần suất trên bộ đánh giá cố định thay vì chạy theo từng ca lẻ.

KHÔNG XOÁ THẲNG ý không đạt tầng 3 — hạ `confidence` và gắn nhãn "AI suy luận". Xoá quá tay
thì tóm tắt cụt lủn, người dùng kêu thiếu ý.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from pydantic import BaseModel, Field

from src.agents.formatting import Segment, as_numbered_transcript, context_window
from src.agents.nodes.analyst import Summary, SummaryItem
from src.services.llm import ainvoke_ket_qua, get_structured_llm

logger = logging.getLogger(__name__)

# Số đoạn lấy thêm mỗi bên khi dựng ngữ cảnh cho tầng 3.
CONTEXT_RADIUS = 2
MAX_CONCURRENCY = 4

# Điểm tin cậy theo phán quyết của tầng 3.
DIEM = {"supported": 1.0, "partial": 0.5, "unsupported": 0.2}


class Verdict(BaseModel):
    verdict: Literal["supported", "partial", "unsupported"] = Field(
        description=(
            "supported = đoạn gốc khẳng định đúng toàn bộ ý; "
            "partial = đúng một phần, phần còn lại là suy luận; "
            "unsupported = đoạn gốc không nói điều này"
        )
    )
    reason: str = Field(description="Một câu ngắn giải thích vì sao, tiếng Việt")
    curator_nghi_ngo: bool = Field(
        default=False,
        description=(
            "True nếu text_cleaned có từ/tên KHÔNG suy ra được từ text_raw — dấu hiệu "
            "Curator sửa sai chứ không phải Analyst bịa"
        ),
    )


class ItemCritique(BaseModel):
    """Kết quả kiểm chứng một ý (không phải schema của LLM — do agent tự dựng)."""

    index: int
    content: str
    verdict: str
    confidence: float
    reason: str
    evidence_bo: list[str] = Field(default_factory=list)  # evidence bị loại ở tầng 1/2
    curator_nghi_ngo: bool = False


CRITIC_PROMPT = """Bạn là người soát biên bản họp. Nhiệm vụ: kiểm tra một Ý TÓM TẮT có được
các đoạn transcript gốc chứng minh hay không. KHÔNG viết lại ý, chỉ phán quyết.

=== Ý CẦN KIỂM CHỨNG ===
{claim}

=== NGỮ CẢNH CHUNG ===
Các chủ đề được bàn trong phần này của cuộc họp: {block_topics}

=== BẰNG CHỨNG & ĐOẠN GỐC ===
{evidence}

CÁCH PHÁN QUYẾT:
- `supported`   : các đoạn gốc khẳng định ĐÚNG TOÀN BỘ nội dung của ý.
- `partial`     : đúng một phần; phần còn lại là suy luận hợp lý nhưng đoạn gốc không nói ra.
- `unsupported` : đoạn gốc không nói điều này, hoặc nói điều ngược lại.

LƯU Ý QUAN TRỌNG:
1. Ý được phép DIỄN ĐẠT LẠI, không cần trùng chữ với đoạn gốc. Chỉ xét NGHĨA.
2. Đoạn lân cận (có đánh dấu "ngữ cảnh") được tính là bằng chứng hợp lệ — một ý thường rút
   ra từ nhiều câu liền nhau, đừng đòi mọi thông tin phải nằm trong đúng một đoạn.
3. `text_thô` là lời nhận dạng tự động chưa sửa, `text_sạch` là bản đã chỉnh. Nếu `text_sạch`
   xuất hiện một TÊN RIÊNG hoặc THUẬT NGỮ mà `text_thô` nghe hoàn toàn khác và không thể suy
   ra được, hãy đặt `curator_nghi_ngo = true` — đó là lỗi ở bước làm sạch, không phải bước
   tóm tắt.

Trả lời ngắn gọn bằng tiếng Việt."""


# ---------------------------------------------------------------------------
# Tầng 1 & 2 — Python thuần, miễn phí
# ---------------------------------------------------------------------------


def _tang_1_2(item: SummaryItem, by_id: dict[str, Segment]) -> tuple[list, list[str]]:
    """Trả về (evidence còn lại, lý do loại).

    Tầng 1: mã đoạn phải tồn tại.
    Tầng 2: `quote` phải nằm trong `text_cleaned` của đúng đoạn đó.
    """
    giu, bo = [], []
    for e in item.evidence:
        seg = by_id.get(e.segment_id)
        if seg is None:
            bo.append(f"{e.segment_id}: mã đoạn không có thật (tầng 1)")
            continue
        if e.quote.strip().lower() not in seg.text.lower():
            bo.append(f"{e.segment_id}: quote không có trong đoạn gốc (tầng 2)")
            continue
        giu.append(e)
    return giu, bo


# ---------------------------------------------------------------------------
# Tầng 3 — LLM
# ---------------------------------------------------------------------------


def _dung_bang_chung(item: SummaryItem, segments: list[Segment], by_id: dict) -> str:
    """Với mỗi evidence: đoạn đó (thô + sạch) và các đoạn lân cận làm ngữ cảnh."""
    khoi = []
    da_co: set[str] = set()
    for e in item.evidence:
        seg = by_id[e.segment_id]
        khoi.append(f"--- Trích dẫn từ {seg.id} ---")
        khoi.append(f'  quote Analyst đưa ra : "{e.quote}"')
        khoi.append(f"  text_sạch ({seg.id})  : {seg.text_cleaned}")
        khoi.append(f"  text_thô  ({seg.id})  : {seg.text_raw}")
        da_co.add(seg.id)

        lan_can = [s for s in context_window(segments, seg.id, CONTEXT_RADIUS) if s.id not in da_co]
        if lan_can:
            khoi.append("  ngữ cảnh (đoạn lân cận):")
            khoi.append("    " + as_numbered_transcript(lan_can).replace("\n", "\n    "))
            da_co.update(s.id for s in lan_can)
        khoi.append("")
    return "\n".join(khoi)


async def _tang_3(item: SummaryItem, segments: list[Segment], by_id: dict, topics: str) -> Verdict:
    llm = get_structured_llm(Verdict, temperature=0.0)
    prompt = CRITIC_PROMPT.format(
        claim=item.content,
        block_topics=topics or "(không có)",
        evidence=_dung_bang_chung(item, segments, by_id),
    )
    try:
        # ainvoke_ket_qua tự thử lại + phát hiện trường hợp LLM trả về None (không raise) —
        # trước đây gọi thẳng llm.ainvoke() thì None lọt qua except bên dưới, rồi vỡ ở chỗ
        # đọc `.verdict` bên ngoài hàm này, dạng lỗi y hệt đã gặp thật ở Curator.
        return await ainvoke_ket_qua(llm, prompt, ten="Critic")
    except Exception as exc:
        logger.warning("Critic tầng 3 lỗi ở ý '%s': %s", item.content[:40], exc)
        # Lỗi kỹ thuật KHÔNG được biến thành phán quyết xấu -> giữ nguyên, đánh dấu chưa kiểm
        return Verdict(verdict="partial", reason="Chưa kiểm chứng được (lỗi kỹ thuật)")


# ---------------------------------------------------------------------------


async def critique(
    summary: Summary, segments: list[Segment]
) -> tuple[Summary, list[ItemCritique]]:
    """Kiểm chứng toàn bộ ý trong bản tóm tắt. Ghi `confidence` vào từng ý."""
    by_id = {s.id: s for s in segments}
    topic_of_block = {bt.block_id: bt.topics for bt in summary.block_topics}

    # --- Tầng 1 & 2 ---
    con_lai: list[tuple[int, SummaryItem, list[str]]] = []
    ket_qua: list[ItemCritique] = []
    for i, item in enumerate(summary.items):
        giu, bo = _tang_1_2(item, by_id)
        if not giu:
            ket_qua.append(
                ItemCritique(
                    index=i,
                    content=item.content,
                    verdict="drop",
                    confidence=0.0,
                    reason="Mất sạch bằng chứng ở tầng 1/2",
                    evidence_bo=bo,
                )
            )
            continue
        item.evidence = giu
        con_lai.append((i, item, bo))

    # --- Tầng 3, chạy song song ---
    sem = asyncio.Semaphore(MAX_CONCURRENCY)

    async def run(item: SummaryItem) -> Verdict:
        async with sem:
            khoi = by_id[item.evidence[0].segment_id].block_id
            return await _tang_3(item, segments, by_id, topic_of_block.get(khoi, ""))

    verdicts = await asyncio.gather(*(run(it) for _, it, _ in con_lai))

    for (i, item, bo), v in zip(con_lai, verdicts):
        ket_qua.append(
            ItemCritique(
                index=i,
                content=item.content,
                verdict=v.verdict,
                confidence=DIEM[v.verdict],
                reason=v.reason,
                evidence_bo=bo,
                curator_nghi_ngo=v.curator_nghi_ngo,
            )
        )

    # Bỏ khỏi bản tóm tắt các ý mất sạch bằng chứng; ý còn lại giữ nguyên, chỉ mang confidence
    bi_loai = {c.index for c in ket_qua if c.verdict == "drop"}
    summary.items = [it for i, it in enumerate(summary.items) if i not in bi_loai]

    ket_qua.sort(key=lambda c: c.index)
    return summary, ket_qua


def critique_sync(summary: Summary, segments: list[Segment]) -> tuple[Summary, list[ItemCritique]]:
    return asyncio.run(critique(summary, segments))
