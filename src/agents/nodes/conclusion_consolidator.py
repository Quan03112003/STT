"""Hợp nhất quyết định bị tách khỏi ngữ cảnh bởi ranh giới block."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from src.agents.date_grounding import bo_dau
from src.agents.formatting import Block, Segment, as_blocked_transcript
from src.agents.nodes.analyst import Evidence
from src.services.llm import ainvoke_ket_qua, get_structured_llm

logger = logging.getLogger(__name__)

_DAU_HIEU_CHOT = (
    "chot",
    "quyet dinh",
    "thong nhat",
    "dong y",
    "nhat tri",
    "vay lam",
    "ok luon",
    "trien khai luon",
    "duyet",
)
_MAU_DAU_HIEU_CHOT = tuple(
    (dau_hieu, re.compile(rf"\b{re.escape(dau_hieu)}\b"))
    for dau_hieu in _DAU_HIEU_CHOT
)
_CHOT_CO_NGHIA_KET_LUAN = re.compile(r"\b(?:chốt|chot)\b")


def _co_dau_hieu_chot(text: str) -> bool:
    text_bo_dau = bo_dau(text, ke_ca_chu_d=True)
    for dau_hieu, mau in _MAU_DAU_HIEU_CHOT:
        for ket_qua in mau.finditer(text_bo_dau):
            # Bỏ dấu làm chốt/chợt/chót/chọt cùng thành "chot"; nhìn lại nguồn để chỉ
            # nhận đúng động từ kết luận (hoặc bản ASR không dấu).
            if dau_hieu == "chot" and not _CHOT_CO_NGHIA_KET_LUAN.search(text.lower()):
                continue
            # "duyệt binh" là một cụm từ khác nghĩa, không phải phê duyệt phương án.
            if dau_hieu == "duyet" and re.match(r"\s+binh\b", text_bo_dau[ket_qua.end() :]):
                continue
            return True
    return False


class IndexedFact(Protocol):
    type: str
    topic: str
    content: str


class ConclusionProposal(BaseModel):
    """Một decision do bước hợp nhất đề xuất; pipeline cũ vẫn phải kiểm chứng."""

    type: Literal["decision"] = "decision"
    topic: str
    content: str
    owner_name: str = ""
    due_date: str = ""
    evidence: list[Evidence] = Field(min_length=1)


class ConclusionBatch(BaseModel):
    facts: list[ConclusionProposal] = Field(default_factory=list)


CONSOLIDATOR_PROMPT = """Bạn là thư ký hợp nhất các quyết định xuyên ranh giới transcript.

Đây là các đoạn có dấu hiệu chốt trong cuộc họp, kèm ngữ cảnh xung quanh, và danh sách
mục đã trích được. Với mỗi đoạn: nếu nó là quyết định ĐÃ CHỐT thật, hãy viết lại thành
một dòng decision tự đủ nghĩa (nêu rõ chốt cái gì, dựa vào ngữ cảnh trong cửa sổ).
Nếu quyết định đó đã có trong danh sách rồi thì bỏ qua. Nếu chỉ là đang bàn, bỏ qua.
Không được suy ra quyết định từ đoạn không có trong dữ liệu trên.

Mỗi decision phải có ít nhất một evidence. segment_id phải có trong cửa sổ và quote phải
sao chép nguyên văn từ đúng segment đó.

=== CÁC CỬA SỔ CÓ DẤU HIỆU CHỐT ===
{windows}

=== CHỈ MỤC FACT ĐÃ CÓ (type|topic|content) ===
{fact_index}
"""


class ConclusionConsolidator:
    """Tìm cửa sổ ứng viên bằng Python rồi đề xuất decision bằng một lượt LLM."""

    def __init__(self, segments: list[Segment], blocks: list[Block]) -> None:
        self._segments = segments
        self._blocks = blocks

    def tim_cua_so(self) -> list[tuple[int, int]]:
        """Trả các khoảng nửa mở ±3 segment, đã gộp khi chồng nhau."""
        khoang = []
        for vi_tri, segment in enumerate(self._segments):
            if _co_dau_hieu_chot(segment.text):
                khoang.append((max(0, vi_tri - 3), min(len(self._segments), vi_tri + 4)))

        da_gop: list[tuple[int, int]] = []
        for bat_dau, ket_thuc in khoang:
            if da_gop and bat_dau < da_gop[-1][1]:
                truoc_bat_dau, truoc_ket_thuc = da_gop[-1]
                da_gop[-1] = (truoc_bat_dau, max(truoc_ket_thuc, ket_thuc))
            else:
                da_gop.append((bat_dau, ket_thuc))
        return da_gop

    def _render_windows(self, windows: list[tuple[int, int]]) -> str:
        rendered: list[str] = []
        for thu_tu, (bat_dau, ket_thuc) in enumerate(windows, start=1):
            ma_doan = {segment.id for segment in self._segments[bat_dau:ket_thuc]}
            cac_block = [
                Block(
                    id=block.id,
                    header=block.header,
                    start_ms=block.start_ms,
                    end_ms=block.end_ms,
                    segments=[segment for segment in block.segments if segment.id in ma_doan],
                )
                for block in self._blocks
                if any(segment.id in ma_doan for segment in block.segments)
            ]
            rendered.append(
                f"--- Cửa sổ {thu_tu} ---\n"
                f"{as_blocked_transcript(cac_block, use_cleaned=True)}"
            )
        return "\n\n".join(rendered)

    async def de_xuat(self, existing_facts: Sequence[IndexedFact]) -> list[ConclusionProposal]:
        windows = self.tim_cua_so()
        if not windows:
            return []

        fact_index = "\n".join(
            f"{fact.type}|{fact.topic}|{fact.content[:80]}" for fact in existing_facts
        ) or "(trống)"
        prompt = CONSOLIDATOR_PROMPT.format(
            windows=self._render_windows(windows),
            fact_index=fact_index,
        )
        try:
            llm = get_structured_llm(ConclusionBatch, temperature=0.2)
            batch: ConclusionBatch = await ainvoke_ket_qua(
                llm,
                prompt,
                ten="ConclusionConsolidator",
            )
        except Exception as exc:
            logger.warning("Conclusion Consolidator lỗi, giữ nguyên kết quả MAP: %s", exc)
            return []
        return list(batch.facts)
