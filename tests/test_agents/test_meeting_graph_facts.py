"""Fact Extractor trong graph: không ghi error, chạy song song Analyst."""

import pytest

from src.agents import meeting_graph as mg
from src.agents.formatting import Block, Segment, Transcript
from src.agents.meeting_graph import fact_extractor_node, meeting_agent


def _tr() -> Transcript:
    seg = Segment(id="S1", start_ms=0, end_ms=1000, text_raw="chốt DeepSeek")
    block = Block(id="B1", header="x", start_ms=0, end_ms=1000, segments=[seg])
    return Transcript(
        source_type="audio_job",
        source_id="job",
        title="t",
        total_duration_sec=1,
        blocks=[block],
    )


def test_graph_co_node_fact_extractor():
    assert "fact_extractor" in meeting_agent.nodes


@pytest.mark.asyncio
async def test_fact_extractor_bo_qua_nguon_meeting():
    tr = _tr()
    tr.source_type = "meeting"
    out = await fact_extractor_node({"transcript": tr})
    assert out["facts"] == []
    assert "audio_job" in out["fact_warnings"][0]


@pytest.mark.asyncio
async def test_fact_extractor_node_khong_gan_error(monkeypatch):
    async def boom(*_a, **_k):
        raise RuntimeError("llm down")

    monkeypatch.setattr("src.agents.meeting_graph.extract_facts", boom)
    out = await fact_extractor_node({"transcript": _tr()})
    assert "error" not in out
    assert out["facts"] == []
    assert out["fact_warnings"]


@pytest.mark.asyncio
async def test_sau_curator_analyst_va_extractor_cung_chay(monkeypatch):
    ran: list[str] = []

    async def curator(state):
        ran.append("curator")
        return {}

    async def analyst(state):
        ran.append("analyst")
        return {"summary": None}

    async def critic(state):
        ran.append("critic")
        return {}

    async def highlighter(state):
        ran.append("highlighter")
        return {"highlights": []}

    async def extractor(state):
        ran.append("fact_extractor")
        return {"facts": [], "fact_warnings": []}

    monkeypatch.setattr(mg, "curator_node", curator)
    monkeypatch.setattr(mg, "analyst_node", analyst)
    monkeypatch.setattr(mg, "critic_node", critic)
    monkeypatch.setattr(mg, "highlighter_node", highlighter)
    monkeypatch.setattr(mg, "fact_extractor_node", extractor)

    agent = mg.build_meeting_graph()
    await agent.ainvoke({"transcript": _tr()})
    assert "curator" in ran
    assert "analyst" in ran
    assert "fact_extractor" in ran
    assert "highlighter" in ran
