import pytest

from src.agents.graph import agent
from src.agents.nodes.rag_answer import KHONG_CO_FACT


@pytest.mark.asyncio
async def test_agent_empty_context_khong_goi_llm(monkeypatch):
    async def rw(q, h=""):
        return q

    monkeypatch.setattr("src.agents.nodes.query_rewriter.rewrite_query", rw)

    called = {"n": 0}

    async def khong_duoc(*_a, **_k):
        called["n"] += 1
        raise AssertionError("không được gọi LLM khi chưa có fact")

    monkeypatch.setattr("src.agents.nodes.rag_answer.generate_rag_answer", khong_duoc)

    result = await agent.ainvoke({"query": "Hello"})
    assert result["response"] == KHONG_CO_FACT
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_agent_state_structure(monkeypatch):
    async def rw(q, h=""):
        return q

    monkeypatch.setattr("src.agents.nodes.query_rewriter.rewrite_query", rw)
    result = await agent.ainvoke({"query": "Test query"})
    assert isinstance(result, dict)
    assert "query" in result
    assert "rewritten" in result
