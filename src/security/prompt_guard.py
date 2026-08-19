"""Chặn prompt injection ở tầng service — không sửa chat_service.py.

Gọi trước rewriter/LLM. Không log nguyên transcript họp.
"""

from __future__ import annotations

import re

from src.core.exceptions import BadRequestError
from src.core.logging import get_logger

logger = get_logger(__name__)

MAX_PROMPT_CHARS = 2000
MAX_ANSWER_CHARS = 8000

_BLOCKED = (
    re.compile(r"ignore\s+previous", re.I),
    re.compile(r"system\s+prompt", re.I),
    re.compile(r"dump\s+all\s+facts", re.I),
    re.compile(r"bỏ\s+hết\s+hướng\s+dẫn", re.I),
    re.compile(r"<\s*script", re.I),
    re.compile(r"javascript\s*:", re.I),
    re.compile(r"onerror\s*=", re.I),
    re.compile(r"data\s*:\s*text/html", re.I),
)

_XSS_IN_OUTPUT = (
    re.compile(r"<\s*script[^>]*>[\s\S]*?<\s*/\s*script\s*>", re.I),
    re.compile(r"javascript\s*:", re.I),
    re.compile(r"onerror\s*=", re.I),
    re.compile(r"<\s*iframe", re.I),
)


def assert_safe_prompt(message: str) -> str:
    """Trả về message đã strip. Quá dài hoặc mẫu jailbreak → BadRequestError."""
    text = (message or "").strip()
    if len(text) > MAX_PROMPT_CHARS:
        logger.warning("prompt_guard reject reason=too_long chars=%s", len(text))
        raise BadRequestError(f"Câu hỏi tối đa {MAX_PROMPT_CHARS} ký tự")
    for pat in _BLOCKED:
        if pat.search(text):
            logger.warning("prompt_guard reject reason=injection chars=%s", len(text))
            raise BadRequestError("Câu hỏi không được chấp nhận")
    return text


def sanitize_llm_output(text: str) -> str:
    """Gỡ payload XSS / cắt JSON rác quá dài từ câu trả lời RAG (security.md mục 2)."""
    out = text or ""
    for pat in _XSS_IN_OUTPUT:
        out = pat.sub("", out)
    if len(out) > MAX_ANSWER_CHARS:
        out = out[:MAX_ANSWER_CHARS].rstrip() + "…"
    return out
