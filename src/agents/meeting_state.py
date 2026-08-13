"""State cho pipeline tóm tắt cuộc họp — Curator → (Analyst ∥ Fact Extractor) → Critic → Highlighter.

Dùng chung cho cả 2 nguồn (upload MP3 / cuộc họp LiveKit), vì các agent chỉ đọc
`Transcript`/`Segment`, không quan tâm `source_type`.
"""

from __future__ import annotations

from typing import TypedDict

from src.agents.formatting import Transcript
from src.agents.nodes.analyst import Summary
from src.agents.nodes.critic import ItemCritique
from src.agents.nodes.fact_extractor import ExtractedFact
from src.agents.nodes.highlighter import Highlight


class MeetingState(TypedDict, total=False):
    """`transcript` mang cả `segments`/`blocks`.

    Curator sửa TẠI CHỖ (in-place) trên các `Segment` bên trong `transcript.blocks[*].segments`
    — `transcript.segments` chỉ là view phẳng trỏ tới CÙNG các object đó, không phải bản sao.
    Nên node sau không cần đọc lại `transcript` từ đầu, `state["transcript"].segments` luôn
    là bản mới nhất.
    """

    transcript: Transcript
    summary: Summary
    analyst_warnings: list[str]
    critiques: list[ItemCritique]
    highlights: list[Highlight]
    highlight_warnings: list[str]
    facts: list[ExtractedFact]
    fact_warnings: list[str]
    error: str | None
