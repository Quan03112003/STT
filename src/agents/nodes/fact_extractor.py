"""Agent FACT EXTRACTOR — biên bản sự kiện theo góc thư ký chuyên nghiệp.

Phạm vi (Phase này): chỉ nguồn `audio_job` (file MP3). Meeting/message để sau.

Đầu vào : list[Block] / list[Segment] đã qua Curator (`text_cleaned`)
Đầu ra  : list[ExtractedFact] — mỗi dòng như một mục trong biên bản họp

THƯ KÝ CẦN GÌ (không phải tóm tắt dài):
- Đọc một dòng là biết: loại gì · chủ đề · ai · việc gì · hạn nào
- Mỗi mục tự đứng được khi tách khỏi cuộc họp (để RAG/Planner dùng sau)
- Có bằng chứng (mã đoạn + nguyên văn) để đối chiếu

THUẬT TOÁN: MAP theo block (song song) → REDUCE bằng Python (ghép + validate).
Giống Highlighter — KHÔNG cắt lô 8 đoạn kiểu Curator.

KIỂM CHỨNG: Python thuần lọc `segment_id` bịa. Không gọi Critic LLM ở đây.

Tái sử dụng `Evidence` từ analyst.py.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from src.agents.formatting import Block, Segment, as_blocked_transcript
from src.agents.nodes.analyst import Evidence
from src.db.enums import FactType
from src.services.llm import ainvoke_ket_qua, get_structured_llm

logger = logging.getLogger(__name__)

MAX_CONCURRENCY = 4

FactTypeLiteral = Literal["decision", "commitment", "open_question", "risk", "info"]

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ExtractedFact(BaseModel):
    """Một mục biên bản — ánh xạ gần 1-1 sang bảng `facts`.

    Cách viết (bắt buộc theo loại):
    - decision:     đã chốt X (vì Y nếu có) — không viết dạng đang bàn
    - commitment:   [ai] sẽ làm [việc]; hạn [ngày] nếu có → điền owner_name + due_date
    - open_question: còn bỏ ngỏ: [câu hỏi]; ai cần trả lời → owner_name nếu biết
    - risk:         rủi ro: [điều gì] → [hậu quả nếu có]
    - info:         ghi nhận số liệu / ràng buộc / mốc quan trọng (không phải việc phải làm)
    """

    type: FactTypeLiteral = Field(
        description=(
            "Loại mục biên bản: decision | commitment | open_question | risk | info"
        )
    )
    topic: str = Field(
        description="Nhãn chủ đề ngắn 2–5 từ để thư ký nhóm biên bản, ví dụ 'Deadline demo'"
    )
    content: str = Field(
        description=(
            "Câu biên bản đầy đủ, tự đứng được khi đọc riêng. "
            "Phải có đủ danh từ riêng (tên người, dự án, công nghệ, ngày) — "
            "cấm đại từ mơ hồ 'anh ấy / cái đó / đề xuất kia'."
        )
    )
    owner_name: str = Field(
        default="",
        description=(
            "Người chịu trách nhiệm theo transcript: "
            "commitment = người nhận việc; open_question = người cần trả lời; "
            "các loại khác để rỗng trừ khi họp chỉ rõ ai theo dõi. "
            "Ghi đúng cách gọi trong họp (vd 'anh Tiến', 'Nam')."
        ),
    )
    due_date: str = Field(
        default="",
        description=(
            "Hạn hoàn thành dạng YYYY-MM-DD nếu họp nêu được ngày cụ thể. "
            "Không suy diễn ngày; không chắc thì để rỗng (có thể nhắc hạn trong content)."
        ),
    )
    evidence: list[Evidence] = Field(
        min_length=1,
        description="Ít nhất 1 bằng chứng: segment_id có thật + quote nguyên văn từ đúng đoạn đó",
    )

    @field_validator("topic", "content", "owner_name", "due_date", mode="before")
    @classmethod
    def _strip_str(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class FactBatch(BaseModel):
    """Đầu ra LLM cho MỘT block (bước MAP)."""

    facts: list[ExtractedFact] = Field(
        default_factory=list,
        description="Các mục biên bản trong block; rỗng nếu chỉ xã giao / ngoài lề",
    )


EXTRACTOR_PROMPT = """Bạn là thư ký chuyên nghiệp soạn BIÊN BẢN HỌP từ một phần transcript.

Người đọc biên bản SAU NÀY không dự họp — họ chỉ thấy từng dòng fact. Vì vậy mỗi dòng
phải tự đủ nghĩa: ai, việc gì, chốt gì, hạn nào.

Mỗi đoạn transcript: [Mã đoạn | mốc thời gian] nội dung

=== CÁC LOẠI MỤC (`type`) — chỉ dùng đúng 5 loại ===

1) decision — Điều ĐÃ CHỐT
   · Chỉ ghi khi có dấu hiệu chốt: "chốt", "vậy quyết định", "ok làm X", đồng thuận rõ
   · Không ghi ý kiến đang bàn / chưa ngã ngũ
   · Ví dụ content: "Nhóm chốt dùng DeepSeek thay OpenRouter vì đã có khoá và chi phí thấp hơn"

2) commitment — Việc AI ĐÓ NHẬN LÀM (action item)
   · Bắt buộc điền owner_name = tên người nhận việc như trong transcript
   · Có hạn thì due_date = YYYY-MM-DD; không suy ra ngày nếu họp không nói
   · content dạng: "[Tên] sẽ [việc cụ thể]; hạn [nếu có]"
   · Ví dụ: owner_name="Tiến", due_date="2026-09-15",
     content="Tiến hoàn thành fine-tune PhoWhisper và gửi báo cáo; hạn 15/9"

3) open_question — Còn bỏ ngỏ, CHƯA có câu trả lời trong đoạn này
   · owner_name = người được giao đi tìm câu trả lời (nếu có); không có thì rỗng
   · Ví dụ content: "Chưa chốt nhà cung cấp embedding tiếng Việt nào sẽ dùng cho RAG"

4) risk — Rủi ro / trở ngại được nêu rõ
   · Ví dụ content: "Rủi ro thiếu GPU khiến pipeline STT local chậm trên máy Mac M1"

5) info — Thông tin nền ĐÁNG GHI (số liệu, ngân sách, mốc, ràng buộc kỹ thuật)
   · Không phải việc phải làm, không phải quyết định
   · Ví dụ content: "Ngân sách cloud Modal dự kiến dưới 50 USD/tháng cho giai STT"

=== LOẠI BỎ HOÀN TOÀN ===
- Chào hỏi, cảm ơn, xã giao, kết thúc buổi
- Nói đùa, ngoài lề, câu đệm, lặp lại
- Ý kiến cá nhân chưa được chốt thành quyết định / việc / rủi ro

=== QUY TẮC VIẾT NHƯ THƯ KÝ ===
1. `topic`: 2–5 từ, gọi đúng việc (vd "Chọn LLM", "Phân công STT") — không viết cả câu.
2. `content`: 1 câu (tối đa 2), tiếng Việt, đủ tên riêng. Cấm "anh ấy / cái đó / đề xuất kia".
3. Mỗi fact ≥ 1 `evidence`. `segment_id` phải có thật trong transcript. `quote` sao chép
   NGUYÊN VĂN đúng đoạn đó — không diễn giải, không ghép hai đoạn thành một quote.
4. Một ý xuyên nhiều đoạn → nhiều evidence, vẫn chỉ một fact.
5. Không chắc là decision hay chỉ đang bàn → ưu tiên open_question hoặc bỏ, đừng bịa "đã chốt".
6. Không nhân bản: cùng một việc không tách thành decision + commitment trừ khi họp vừa chốt
   hướng đi vừa giao người làm (khi đó mới tách 2 mục).

=== TRANSCRIPT ===
{transcript}"""


def validate_fact_evidence(
    facts: list[ExtractedFact], segments: list[Segment]
) -> tuple[list[ExtractedFact], list[str]]:
    """Lọc mã đoạn bịa + type sai + chuẩn hoá nhẹ theo chuẩn thư ký (Python thuần)."""
    hop_le = {s.id for s in segments}
    canh_bao: list[str] = []
    giu: list[ExtractedFact] = []

    for fact in facts:
        tot = [e for e in fact.evidence if e.segment_id in hop_le]
        bia = [e.segment_id for e in fact.evidence if e.segment_id not in hop_le]
        if bia:
            canh_bao.append(f"mã đoạn không có thật: {bia} (fact: {fact.content[:45]}…)")
        if not tot:
            canh_bao.append(f"BỎ fact vì mất sạch bằng chứng: {fact.content[:45]}…")
            continue
        try:
            loai = FactType(fact.type).value
        except ValueError:
            canh_bao.append(f"BỎ fact vì type không hợp lệ '{fact.type}': {fact.content[:45]}…")
            continue

        topic = fact.topic.strip()
        content = fact.content.strip()
        owner = fact.owner_name.strip()
        due = fact.due_date.strip()

        if not content:
            canh_bao.append("BỎ fact vì content rỗng")
            continue
        if not topic:
            # Thư ký luôn có nhãn mục — thiếu thì lấy vài từ đầu content, không bỏ cả fact
            topic = " ".join(content.split()[:4])
            canh_bao.append(f"thiếu topic — gán tạm: {topic}")

        if due and not _ISO_DATE.match(due):
            canh_bao.append(f"due_date không phải YYYY-MM-DD ('{due}') — xoá hạn, giữ trong content")
            due = ""

        if loai == FactType.COMMITMENT.value and not owner:
            canh_bao.append(
                f"commitment thiếu owner_name (nên có người nhận việc): {content[:45]}…"
            )

        giu.append(
            fact.model_copy(
                update={
                    "type": loai,
                    "topic": topic,
                    "content": content,
                    "owner_name": owner,
                    "due_date": due,
                    "evidence": tot,
                }
            )
        )

    return giu, canh_bao


def _khur_trung_trong_lan(facts: list[ExtractedFact]) -> tuple[list[ExtractedFact], list[str]]:
    """Bỏ fact trùng content (không phân biệt hoa thường) trong cùng một lần trích."""
    canh_bao: list[str] = []
    seen: set[str] = set()
    out: list[ExtractedFact] = []
    for f in facts:
        key = f.content.strip().lower()
        if key in seen:
            canh_bao.append(f"BỎ fact trùng nội dung: {f.content[:45]}…")
            continue
        seen.add(key)
        out.append(f)
    return out, canh_bao


async def _trich_trong_block(block: Block) -> list[ExtractedFact]:
    """MAP: soạn mục biên bản trong MỘT block (~7–8 phút)."""
    if not block.segments:
        return []
    llm = get_structured_llm(FactBatch, temperature=0.2)
    prompt = EXTRACTOR_PROMPT.format(transcript=as_blocked_transcript([block]))
    try:
        batch: FactBatch = await ainvoke_ket_qua(llm, prompt, ten=f"FactExtractor/{block.id}")
        return list(batch.facts)
    except Exception as exc:
        logger.warning("Fact Extractor lỗi ở block %s: %s", block.id, exc)
        return []


async def extract_facts(
    segments: list[Segment],
    blocks: list[Block] | None = None,
) -> tuple[list[ExtractedFact], list[str]]:
    """MAP theo block → validate evidence/chuẩn thư ký → khử trùng trong lần chạy."""
    if not segments:
        return [], []

    if blocks is None:
        blocks = [
            Block(
                id="B1",
                header="toàn bộ",
                start_ms=segments[0].start_ms,
                end_ms=segments[-1].end_ms,
                segments=list(segments),
            )
        ]

    sem = asyncio.Semaphore(MAX_CONCURRENCY)

    async def run(b: Block) -> list[ExtractedFact]:
        async with sem:
            return await _trich_trong_block(b)

    theo_block = await asyncio.gather(*(run(b) for b in blocks))
    gop = [f for nhom in theo_block for f in nhom]

    facts, canh_bao = validate_fact_evidence(gop, segments)
    facts, them = _khur_trung_trong_lan(facts)
    canh_bao.extend(them)

    logger.info("Fact Extractor: %d mục biên bản (%d cảnh báo)", len(facts), len(canh_bao))
    return facts, canh_bao


def extract_facts_sync(
    segments: list[Segment],
    blocks: list[Block] | None = None,
) -> tuple[list[ExtractedFact], list[str]]:
    return asyncio.run(extract_facts(segments, blocks))
