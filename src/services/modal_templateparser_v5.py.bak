"""Strict client contract for the TemplateParser Qwen V5 Modal canary."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from src.config import get_settings

MODEL_LABEL = "Qwen3-4B-Instruct-2507 + TemplateParser V5 checkpoint-77"
_class_cache: Any = None


class TemplateCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw: str
    context_before: str
    previous_line: str
    context_after: str


class TemplatePrediction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_placeholder: bool
    field_key: str = ""
    semantic_group: str = ""
    field_type: Literal["text", "date", "currency", "number"] = "text"
    person_role: str = ""
    party_role: str = ""
    raw_person_role: str = ""
    normalized_person_role: str = ""


class ModalTemplateParserError(RuntimeError):
    pass


ROLE_ALIASES = {
    "MEETING_SECRETARY": "MINUTES_RECORDER",
    "MINUTES_TAKER": "MINUTES_RECORDER",
    "AUTHOR": "DOCUMENT_AUTHOR",
    "MEETING_MINUTES_AUTHOR": "DOCUMENT_AUTHOR",
}


def normalize_prediction(value: TemplatePrediction) -> TemplatePrediction:
    raw = value.person_role.strip().upper()
    normalized = ROLE_ALIASES.get(raw, raw)
    return value.model_copy(
        update={"raw_person_role": raw, "normalized_person_role": normalized, "person_role": normalized}
    )


def _modal_class() -> Any:
    global _class_cache
    if _class_cache is None:
        import modal

        s = get_settings()
        _class_cache = modal.Cls.from_name(
            s.modal_templateparser_v5_app_name,
            s.modal_templateparser_v5_class_name,
            environment_name=s.modal_environment,
        )
    return _class_cache


async def predict_candidates(candidates: list[TemplateCandidate]) -> list[TemplatePrediction]:
    if not candidates:
        return []
    s = get_settings()
    if not s.template_parser_qwen_v5_enabled:
        raise ModalTemplateParserError("TEMPLATE_PARSER_QWEN_V5_ENABLED=false")
    cls = await asyncio.to_thread(_modal_class)
    try:
        raw = await asyncio.wait_for(
            cls().predict_candidates.remote.aio([c.model_dump() for c in candidates]),
            timeout=s.template_parser_qwen_v5_timeout_seconds,
        )
        parsed = [normalize_prediction(TemplatePrediction.model_validate(v)) for v in raw]
    except Exception as exc:
        raise ModalTemplateParserError(f"TemplateParser V5 Modal failed: {exc}") from exc
    if len(parsed) != len(candidates):
        raise ModalTemplateParserError(f"Modal returned {len(parsed)} predictions for {len(candidates)} candidates")
    return parsed


async def health_modal() -> dict[str, Any]:
    cls = await asyncio.to_thread(_modal_class)
    return await cls().health.remote.aio()
