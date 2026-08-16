"""RAG answer node: không gọi LLM khi chưa có fact."""

import pytest

from src.agents.nodes.rag_answer import KHONG_CO_FACT, answer_node, rewrite_node


@pytest.mark.asyncio
async def test_answer_node_khong_fact():
    out = await answer_node({"query": "chốt gì?", "rewritten": "chốt DeepSeek", "context": ""})
    assert out["response"] == KHONG_CO_FACT


@pytest.mark.asyncio
async def test_rewrite_node(monkeypatch):
    async def rw(q, h=""):
        assert q == "cái đó"
        assert "user:" in h
        return "chốt DeepSeek"

    monkeypatch.setattr("src.agents.nodes.query_rewriter.rewrite_query", rw)
    out = await rewrite_node({"query": "cái đó", "history": "user: chốt LLM"})
    assert out["rewritten"] == "chốt DeepSeek"
