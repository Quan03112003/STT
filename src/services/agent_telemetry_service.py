"""Danh mục agent và telemetry best-effort, không làm gián đoạn pipeline AI."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import re
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from src.db.models.agent_telemetry import AgentInvocation
from src.db.session import SessionLocal

logger = logging.getLogger(__name__)

AGENT_CATALOG: dict[str, str] = {
    "curator": "Curator",
    "analyst": "Analyst",
    "critic": "Critic",
    "highlighter": "Highlighter",
    "fact_extractor": "Fact Extractor",
    "qualitative_critic": "Qualitative Critic",
    "conclusion_consolidator": "Conclusion Consolidator",
    "query_rewriter": "Query Rewriter",
    "chat_rag": "Chat RAG",
    "template_field_parser": "Template Field Parser",
    "template_placeholder_namer": "Template Placeholder Namer",
    "field_mapper": "Field Mapper",
}

_ALIASES = {
    "curator": "curator",
    "analyst": "analyst",
    "critic": "critic",
    "highlighter": "highlighter",
    "factextractor": "fact_extractor",
    "qualitativecritic": "qualitative_critic",
    "conclusionconsolidator": "conclusion_consolidator",
    "queryrewriter": "query_rewriter",
    "chatrag": "chat_rag",
    "templatefieldparser": "template_field_parser",
    "templateplaceholdernamer": "template_placeholder_namer",
    "fieldmapper": "field_mapper",
}

_current_user_id: contextvars.ContextVar[uuid.UUID | None] = (
    contextvars.ContextVar("agent_telemetry_user_id", default=None)
)


@contextmanager
def agent_user_context(user_id: uuid.UUID | None) -> Iterator[None]:
    """Gắn user vào mọi agent chạy trong scope, kể cả coroutine và ``to_thread``."""
    token = _current_user_id.set(user_id)
    try:
        yield
    finally:
        _current_user_id.reset(token)


def _token_value(values: Mapping[str, Any], *keys: str) -> int:
    for key in keys:
        value = values.get(key)
        if isinstance(value, (int, float)):
            return max(0, int(value))
    return 0


class _TokenUsageCollector(BaseCallbackHandler):
    """Thu token từ OpenAI/OpenRouter/Gemini mà không đổi shape kết quả agent."""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0

    def _take(self, usage: Mapping[str, Any]) -> bool:
        input_tokens = _token_value(
            usage,
            "input_tokens",
            "prompt_tokens",
            "prompt_token_count",
        )
        output_tokens = _token_value(
            usage,
            "output_tokens",
            "completion_tokens",
            "candidates_token_count",
        )
        if not input_tokens and not output_tokens:
            return False
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        return True

    def on_llm_end(self, response: Any, **_kwargs: Any) -> None:
        llm_output = getattr(response, "llm_output", None)
        if isinstance(llm_output, Mapping):
            usage = llm_output.get("token_usage") or llm_output.get("usage")
            if isinstance(usage, Mapping) and self._take(usage):
                return

        for generation_group in getattr(response, "generations", []) or []:
            for generation in generation_group or []:
                message = getattr(generation, "message", None)
                usage = getattr(message, "usage_metadata", None)
                if isinstance(usage, Mapping) and self._take(usage):
                    continue
                metadata = getattr(message, "response_metadata", None)
                if isinstance(metadata, Mapping):
                    nested = metadata.get("token_usage") or metadata.get("usage_metadata")
                    if isinstance(nested, Mapping):
                        self._take(nested)


def resolve_agent_key(name: str) -> str | None:
    base = name.split("/", 1)[0].split(" (", 1)[0]
    compact = re.sub(r"[^a-z0-9]", "", base.lower())
    return _ALIASES.get(compact)


def record_agent_invocation(
    agent_key: str,
    success: bool,
    *,
    user_id: uuid.UUID | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> None:
    try:
        with SessionLocal() as db:
            db.add(
                AgentInvocation(
                    user_id=user_id,
                    agent_key=agent_key,
                    success=success,
                    input_tokens=max(0, input_tokens),
                    output_tokens=max(0, output_tokens),
                )
            )
            db.commit()
    except Exception as exc:
        logger.debug("Không ghi được telemetry cho agent %s: %s", agent_key, exc)


async def invoke_agent_llm(llm: Any, prompt: str, *, agent_name: str) -> Any:
    """Gọi LLM như cũ và ghi đúng một log cho mỗi request tới provider."""
    agent_key = resolve_agent_key(agent_name)
    user_id = _current_user_id.get()
    token_usage = _TokenUsageCollector()
    try:
        result = await llm.ainvoke(
            prompt,
            config={"callbacks": [token_usage]},
        )
    except Exception:
        if agent_key:
            await asyncio.to_thread(
                record_agent_invocation,
                agent_key,
                False,
                user_id=user_id,
                input_tokens=token_usage.input_tokens,
                output_tokens=token_usage.output_tokens,
            )
        raise

    if agent_key:
        await asyncio.to_thread(
            record_agent_invocation,
            agent_key,
            result is not None,
            user_id=user_id,
            input_tokens=token_usage.input_tokens,
            output_tokens=token_usage.output_tokens,
        )
    return result
