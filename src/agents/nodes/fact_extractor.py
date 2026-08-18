"""Agent FACT EXTRACTOR — biên bản sự kiện theo góc thư ký chuyên nghiệp.

Phạm vi (Phase này): chỉ nguồn `audio_job` (file MP3). Meeting/message để sau.

Đầu vào : list[Block] / list[Segment] đã qua Curator (`text_cleaned`)
Đầu ra  : list[ExtractedFact] — mỗi dòng như một mục trong biên bản họp

THƯ KÝ CẦN GÌ (không phải tóm tắt dài):
- Đọc một dòng là biết: loại gì · chủ đề · ai · việc gì · hạn nào
- Mỗi mục tự đứng được khi tách khỏi cuộc họp (để RAG/Planner dùng sau)
- Có bằng chứng (mã đoạn + nguyên văn) để đối chiếu

THUẬT TOÁN: MAP theo block (song song) → REDUCE bằng Python (ghép + validate) → CHẤM ĐIỂM
(Tier 1 + Tier 2, xem dưới). Giống Highlighter — KHÔNG cắt lô 8 đoạn kiểu Curator.

KIỂM CHỨNG CẤU TRÚC (`validate_fact_evidence`): Python thuần, lọc `segment_id` bịa/type sai/
content rỗng. KHÔNG chấm confidence ở đây — tách hẳn khỏi việc chấm điểm, đúng cách Critic
tách khỏi Analyst trong graph.

CHẤM ĐIỂM ĐỘ TIN CẬY (`FactValidator`, `docs/architecture/18` §"confidence"): 2 tầng, độc lập
theo `type`/trường:
- Tier 1 (`QuantitativeValidator`) — trường định lượng có luật rõ ràng (hiện chỉ có
  `due_date`, xem `date_grounding.py`). Tất định, Python thuần, không gọi LLM.
- Tier 2 (`QualitativeCritic`) — LLM-as-a-Judge chấm "mức độ cam kết" cho `decision`/
  `commitment` (2 type DUY NHẤT có trục này). ⚠️ Tài liệu 18 §1.1 đã đo: LLM tự kiểm không
  bắt được lớp lỗi "hai giá trị đều hợp lý" — nên Tier 2 KHÔNG được tin tuyệt đối. Mọi fact
  Tier 2 chấm < 1.0 vẫn bị gắn `needs_review=True`, bị `retrieval.py` chặn khỏi RAG y hệt
  Tier 1 — không có ngoại lệ, không có tầng nào được tự do bỏ qua Human-in-the-loop.

Tái sử dụng `Evidence` từ analyst.py.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from src.agents.date_grounding import VietnameseDateGrounding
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

    # Ba trường dưới đây KHÔNG nằm trong prompt trích xuất — LLM không được yêu cầu điền, và
    # `FactValidator` (chạy SAU `validate_fact_evidence`) LUÔN ghi đè chúng bằng kết quả của
    # Tier 1/Tier 2, bất kể LLM trích xuất ban đầu có tự trả giá trị gì ở đây hay không.
    # Thiết kế Human-in-the-loop: khi `needs_review=True`, fact vẫn được lưu và vẫn hiện giá
    # trị suy diễn làm gợi ý, nhưng bị chặn khỏi RAG tới khi người dùng duyệt — xem
    # docs/architecture/18 §1.6 (Tier 1) và §"confidence" (Tier 2).
    needs_review: bool = Field(
        default=False,
        description="Do hệ thống tự tính sau khi kiểm chứng — không tự điền trường này.",
    )
    review_fields: list[str] = Field(
        default_factory=list,
        description="Do hệ thống tự tính sau khi kiểm chứng — không tự điền trường này.",
    )
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Do hệ thống tự tính sau khi kiểm chứng — không tự điền trường này.",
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
    """Lọc mã đoạn bịa + type sai + chuẩn hoá nhẹ theo chuẩn thư ký (Python thuần).

    CHỈ kiểm cấu trúc — không chấm `confidence`/`needs_review`. Việc đó là của
    `FactValidator` (Tier 1 + Tier 2), chạy như một bước RIÊNG sau hàm này trong
    `extract_facts()`, giống cách Critic tách khỏi Analyst trong graph.
    """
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
            # Sai ĐỊNH DẠNG (không phải YYYY-MM-DD) — LLM trả rác, không phải suy diễn có
            # cấu trúc. Tier 1 của FactValidator xử lý ca "đúng định dạng nhưng suy diễn".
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


class KetQuaXacMinh:
    """Kết quả CHẤM 1 trường của 1 fact — dùng chung cho cả Tier 1 và Tier 2.

    `dat=False` nghĩa là trường này KHÔNG kiểm chứng được — không nhất thiết là sai, chỉ là
    chưa đủ căn cứ để tin. Cả hai tầng đều có thể sinh ra `KetQuaXacMinh`, và
    `FactValidator._gop_ket_qua` gộp chúng lại mà không cần biết tầng nào đã sinh ra nó —
    đúng nguyên tắc OOP "lập trình theo interface, không theo cài đặt cụ thể".
    """

    __slots__ = ("dat", "confidence", "ten_truong", "ly_do")

    def __init__(self, *, dat: bool, confidence: float, ten_truong: str, ly_do: str = "") -> None:
        self.dat = dat
        self.confidence = confidence
        self.ten_truong = ten_truong
        self.ly_do = ly_do


class QuantitativeValidator:
    """TIER 1 — kiểm định lượng bằng luật tất định (Python thuần, không gọi LLM).

    Thiết kế Human-in-the-loop: KHÔNG xoá giá trị LLM suy diễn — chỉ trả kết quả để người gọi
    (`FactValidator`) quyết định gắn cờ `needs_review`, còn giá trị suy diễn vẫn hiện làm gợi
    ý mặc định cho người dùng chọn (xem docs/architecture/18 §1.6).

    Hiện chỉ có `kiem_dinh_han()` cho `due_date` — đó là trường ĐỊNH LƯỢNG DUY NHẤT tồn tại
    thật trên `ExtractedFact`. KHÔNG thêm method rỗng cho số tiền/MST: `ExtractedFact` chưa có
    field nào cho chúng (xem docs/architecture/18 §2.1) — viết method cho field không tồn tại
    là dead code. Khi schema có field đó, thêm `kiem_dinh_<truong>()` riêng, cùng dạng.
    """

    def __init__(self, seg_theo_ma: dict[str, Segment]) -> None:
        self._seg_theo_ma = seg_theo_ma

    def kiem_dinh_han(
        self, due_date: str, evidence_da_loc: list[Evidence]
    ) -> KetQuaXacMinh | None:
        """Trả `None` nếu fact không có `due_date` (không có gì để kiểm)."""
        if not due_date:
            return None

        nguon = self._gom_nguon_tu_evidence(evidence_da_loc)
        ngay = date.fromisoformat(due_date)
        duoc_noi_ro = VietnameseDateGrounding.ngay_duoc_noi_ro(ngay, nguon)

        return KetQuaXacMinh(
            dat=duoc_noi_ro,
            confidence=1.0 if duoc_noi_ro else 0.5,
            ten_truong="due_date",
            ly_do=(
                ""
                if duoc_noi_ro
                else "Không tìm thấy ngày cụ thể trong bằng chứng — nguồn có thể chỉ nói "
                "khoảng thời gian (vd 'quý hai', 'cuối năm')"
            ),
        )

    def _gom_nguon_tu_evidence(self, evidence_da_loc: list[Evidence]) -> list[str]:
        nguon: list[str] = []
        for bang_chung in evidence_da_loc:
            doan = self._seg_theo_ma.get(bang_chung.segment_id)
            if doan is not None:
                nguon.append(doan.text)
            nguon.append(bang_chung.quote)
        return nguon


class CommitmentAssessment(BaseModel):
    """Đầu ra LLM của `QualitativeCritic` — ép schema, không phải văn bản tự do."""

    score: Literal[1.0, 0.5, 0.2] = Field(
        description=(
            "1.0 = đã đồng thuận/chốt rõ ràng (ví dụ 'chốt vậy nhé', 'đồng ý mức 8%'). "
            "0.5 = mới đề xuất/đang bàn/mục tiêu một phía (ví dụ 'nên phấn đấu', 'cố hoàn "
            "thành trong quý 2'). "
            "0.2 = giả định/ví dụ minh hoạ/đã bị bác bỏ (ví dụ 'nếu phạt 10% thì cao quá', "
            "'giả sử là...')."
        )
    )
    reasoning: str = Field(description="1 câu ngắn giải thích vì sao chấm điểm này")


QUALITATIVE_CRITIC_PROMPT = """Bạn là luật sư rà soát biên bản họp trước khi soạn hợp đồng.

Nhiệm vụ: chấm MỨC ĐỘ CAM KẾT thật sự của một mục biên bản, dựa trên đúng lời nói gốc — không
phải dựa trên cách mục biên bản được VIẾT LẠI (biên bản có thể viết chắc chắn hơn lời nói gốc).

=== THANG ĐIỂM (chỉ dùng đúng 3 giá trị) ===

1.0 — ĐÃ ĐỒNG THUẬN: hai bên (hoặc tất cả người liên quan) đã chốt rõ ràng.
   Ví dụ lời nói: "chốt vậy nhé", "đồng ý mức 8%", "vậy quyết định dùng phương án A"

0.5 — MỚI ĐỀ XUẤT/ĐANG BÀN: một phía đề nghị, mục tiêu, ý định — CHƯA có xác nhận từ phía kia.
   Ví dụ lời nói: "mình nghĩ nên...", "cố gắng hoàn thành trong quý 2", "đề xuất mức 8%"

0.2 — GIẢ ĐỊNH/VÍ DỤ/ĐÃ BỊ BÁC BỎ: nêu ra để minh hoạ hoặc đã bị từ chối, KHÔNG phải điều
   đang được áp dụng.
   Ví dụ lời nói: "nếu phạt 10% thì cao quá", "giả sử trường hợp xấu nhất là...", "thôi bỏ ý đó đi"

=== MỤC BIÊN BẢN CẦN CHẤM ===
{content}

=== LỜI NÓI GỐC (bằng chứng) ===
{nguon}

Chấm điểm CHỈ dựa trên lời nói gốc ở trên, không suy diễn thêm."""


class QualitativeCritic:
    """TIER 2 — LLM-as-a-Judge, chấm "mức độ cam kết" cho fact định tính (decision/commitment).

    ⚠️ RỦI RO ĐÃ ĐO, KHÔNG PHẢI GIẢ ĐỊNH: docs/architecture/18 §1.1 ghi lại 3 lần thử dùng
    LLM tự kiểm để bắt lớp lỗi "hai giá trị đều hợp lý" — cả 3 đều thất bại. Tier này CŨNG là
    LLM nên mang đúng rủi ro đó. Biện pháp giảm rủi ro DUY NHẤT đáng tin: KHÔNG để nó tự do
    quyết định — mọi fact tầng này chấm < 1.0 vẫn bị `needs_review=True`, bị `retrieval.py`
    chặn khỏi RAG giống hệt Tier 1. Xem `FactValidator._gop_ket_qua`.

    Chỉ áp dụng cho `decision`/`commitment` — đây là 2 type DUY NHẤT có trục "mức độ cam
    kết" thật. `open_question` không có gì để chấm (bản chất đã là "chưa có câu trả lời");
    `risk`/`info` không mang tính cam kết. Giới hạn phạm vi này cũng giới hạn chi phí gọi LLM.
    """

    CAC_TYPE_CAN_CHAM: frozenset[str] = frozenset({FactType.DECISION.value, FactType.COMMITMENT.value})

    def __init__(self) -> None:
        # Dựng LLM client TRỄ (khi thật sự chấm điểm), không phải ở đây — instantiate
        # FactValidator không được đòi hỏi credentials nếu Tier 2 chưa từng chạy tới
        # (đúng trường hợp mọi fact type=info/risk/open_question).
        self._llm: object | None = None

    def can_cham(self, loai_fact: str) -> bool:
        return loai_fact in self.CAC_TYPE_CAN_CHAM

    async def cham(self, fact: ExtractedFact, seg_theo_ma: dict[str, Segment]) -> KetQuaXacMinh:
        if self._llm is None:
            self._llm = get_structured_llm(CommitmentAssessment, temperature=0.0)

        nguon = self._gom_nguon_tu_fact(fact, seg_theo_ma)
        prompt = QUALITATIVE_CRITIC_PROMPT.format(content=fact.content, nguon="\n".join(nguon) or "(trống)")

        try:
            ket_qua: CommitmentAssessment = await ainvoke_ket_qua(
                self._llm, prompt, ten=f"QualitativeCritic/{fact.topic}"
            )
        except Exception as exc:
            # Lỗi kỹ thuật KHÔNG được biến thành phán quyết xấu — cùng nguyên tắc Critic đã
            # áp dụng cho SummaryItem (critic.py). 0.5 = "chưa kiểm chứng được", không phải
            # "sai" — nhưng VẪN đưa vào needs_review vì chưa có gì xác nhận nó đúng.
            logger.warning("QualitativeCritic lỗi ở fact '%s': %s", fact.topic, exc)
            return KetQuaXacMinh(
                dat=False, confidence=0.5, ten_truong="commitment_level", ly_do="Lỗi kỹ thuật khi chấm điểm"
            )

        return KetQuaXacMinh(
            dat=ket_qua.score >= 1.0,
            confidence=ket_qua.score,
            ten_truong="commitment_level",
            ly_do=ket_qua.reasoning,
        )

    def _gom_nguon_tu_fact(self, fact: ExtractedFact, seg_theo_ma: dict[str, Segment]) -> list[str]:
        nguon: list[str] = []
        for bang_chung in fact.evidence:
            doan = seg_theo_ma.get(bang_chung.segment_id)
            if doan is not None:
                nguon.append(doan.text)
        return nguon


class FactValidator:
    """Điều phối Tier 1 (định lượng, tất định) và Tier 2 (định tính, LLM-as-a-Judge).

    ĐỊNH TUYẾN theo trường/`type` — không phải fact nào cũng cần cả hai tầng:
    - Có `due_date` → luôn chạy Tier 1 (bất kể `type` gì).
    - `type` thuộc {decision, commitment} → chạy thêm Tier 2.
    - `open_question`/`risk`/`info` KHÔNG `due_date` → không tầng nào áp dụng, giữ
      `confidence=1.0` mặc định — không có gì để nghi ngờ thì không phạt oan (xem
      docs/architecture/18: phạt tràn lan là đúng lỗi đã sửa ở §1.3).

    GỘP KẾT QUẢ khi cả hai tầng cùng áp dụng: lấy `confidence` THẤP HƠN (thận trọng hơn
    thắng — một fact vừa có ngày suy diễn vừa có mức cam kết mơ hồ thì không đáng tin hơn
    fact chỉ dính một lỗi), và `needs_review=True` nếu BẤT KỲ tầng nào không đạt.
    """

    def __init__(self, seg_theo_ma: dict[str, Segment]) -> None:
        self._dinh_luong = QuantitativeValidator(seg_theo_ma)
        self._dinh_tinh = QualitativeCritic()
        self._seg_theo_ma = seg_theo_ma

    async def ap_dung(self, facts: list[ExtractedFact]) -> list[ExtractedFact]:
        sem = asyncio.Semaphore(MAX_CONCURRENCY)

        async def xu_ly_co_gioi_han(fact: ExtractedFact) -> ExtractedFact:
            async with sem:
                return await self._xu_ly_mot_fact(fact)

        return list(await asyncio.gather(*(xu_ly_co_gioi_han(f) for f in facts)))

    async def _xu_ly_mot_fact(self, fact: ExtractedFact) -> ExtractedFact:
        cac_ket_qua: list[KetQuaXacMinh] = []

        ket_qua_tier1 = self._dinh_luong.kiem_dinh_han(fact.due_date, fact.evidence)
        if ket_qua_tier1 is not None:
            cac_ket_qua.append(ket_qua_tier1)

        if self._dinh_tinh.can_cham(fact.type):
            cac_ket_qua.append(await self._dinh_tinh.cham(fact, self._seg_theo_ma))

        if not cac_ket_qua:
            return fact

        return self._gop_ket_qua(fact, cac_ket_qua)

    @staticmethod
    def _gop_ket_qua(fact: ExtractedFact, cac_ket_qua: list[KetQuaXacMinh]) -> ExtractedFact:
        confidence_cuoi = min(ket_qua.confidence for ket_qua in cac_ket_qua)
        truong_can_duyet = sorted({ket_qua.ten_truong for ket_qua in cac_ket_qua if not ket_qua.dat})

        return fact.model_copy(
            update={
                "confidence": confidence_cuoi,
                "needs_review": bool(truong_can_duyet),
                "review_fields": truong_can_duyet,
            }
        )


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
    """MAP theo block → validate cấu trúc → khử trùng → CHẤM ĐIỂM (Tier 1 + Tier 2)."""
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

    if len(blocks) > 1:
        from src.agents.nodes.conclusion_consolidator import ConclusionConsolidator

        de_xuat = await ConclusionConsolidator(segments, blocks).de_xuat(gop)
        gop.extend(ExtractedFact.model_validate(fact.model_dump()) for fact in de_xuat)

    facts, canh_bao = validate_fact_evidence(gop, segments)
    facts, them = _khur_trung_trong_lan(facts)
    canh_bao.extend(them)

    # Chấm điểm SAU khử trùng — không tốn lượt gọi LLM (Tier 2) cho fact sắp bị xoá vì trùng.
    seg_theo_ma = {s.id: s for s in segments}
    facts = await FactValidator(seg_theo_ma).ap_dung(facts)

    logger.info("Fact Extractor: %d mục biên bản (%d cảnh báo)", len(facts), len(canh_bao))
    return facts, canh_bao


def extract_facts_sync(
    segments: list[Segment],
    blocks: list[Block] | None = None,
) -> tuple[list[ExtractedFact], list[str]]:
    return asyncio.run(extract_facts(segments, blocks))
