"""Mẫu test cho tầng service.

Quy ước: `tests/` soi gương `src/` — `src/services/chat_service.py`
→ `tests/test_services/test_chat_service.py`. Tên hàm test: `test_<việc>_<tình huống>`.
"""

import pytest

from src.core.exceptions import ExternalServiceError
from src.services import chat_service


class _FakeAgent:
    """Agent giả để test không cần gọi OpenAI (tốn tiền + chậm + không ổn định)."""

    def __init__(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._result = result or {}
        self._error = error

    async def ainvoke(self, state: dict) -> dict:
        if self._error:
            raise self._error
        return self._result


@pytest.mark.asyncio
async def test_handle_chat_returns_agent_result(monkeypatch):
    fake = _FakeAgent({"response": "Xin chào", "analysis": "greeting"})
    monkeypatch.setattr(chat_service, "agent", fake)

    result = await chat_service.handle_chat("hello")

    assert result.response == "Xin chào"
    assert result.analysis == "greeting"


@pytest.mark.asyncio
async def test_handle_chat_wraps_agent_error(monkeypatch):
    fake = _FakeAgent(error=RuntimeError("LLM timeout"))
    monkeypatch.setattr(chat_service, "agent", fake)

    with pytest.raises(ExternalServiceError):
        await chat_service.handle_chat("hello")
