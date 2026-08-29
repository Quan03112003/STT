"""Strict client contract for the TemplateParser Qwen V5 Modal canary."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from src.config import get_settings
from src.core.logging import get_logger

MODEL_LABEL = "Qwen3-4B-Instruct-2507 + TemplateParser V5 checkpoint-77"
_class_cache: Any = None
logger = get_logger(__name__)


class TemplateCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw: str
    context_before: str
    previous_line: str
    context_after: str


class TemplatePrediction(BaseModel):
    """Stable client schema.

    Negative predictions may legitimately contain null semantic fields on the wire.  We
    accept them and normalise after validating ``is_placeholder``.  Positive predictions
    remain strict for the fields required by TemplateParser.
    """

    model_config = ConfigDict(extra="forbid")
    is_placeholder: bool
    field_key: str | None = None
    label: str | None = None
    semantic_group: str | None = None
    field_type: Literal["text", "date", "currency", "number"] | None = None
    person_role: str | None = None
    party_role: str | None = None
    raw_person_role: str = ""
    normalized_person_role: str = ""
    # Hàng mà GPU không parse nổi. Server đánh dấu thay vì ném lỗi cả lô (xem
    # `templateparser_v5.py`), nên client PHẢI nhận được hai trường này — `extra="forbid"`
    # mà thiếu chúng thì cả RPC lại chết đúng như bug cũ, chỉ khác chỗ chết.
    error: str | None = None
    raw_output: str | None = None

    @model_validator(mode="after")
    def validate_semantics(self) -> "TemplatePrediction":
        if self.is_placeholder:
            if not (self.field_key or "").strip():
                raise ValueError("positive placeholder is missing field_key")
            if self.field_type is None:
                raise ValueError("positive placeholder is missing field_type")
        return self


class ModalTemplateParserError(RuntimeError):
    pass


class ModalTemplateParserTimeout(ModalTemplateParserError):
    pass


ROLE_ALIASES = {
    "MEETING_SECRETARY": "MINUTES_RECORDER",
    "MINUTES_TAKER": "MINUTES_RECORDER",
    "AUTHOR": "DOCUMENT_AUTHOR",
    "MEETING_MINUTES_AUTHOR": "DOCUMENT_AUTHOR",
}


def normalize_prediction(value: TemplatePrediction) -> TemplatePrediction:
    # A rejected candidate has no semantic payload.  Use stable local defaults so callers
    # never fail just because the model returned JSON null for irrelevant fields.
    if not value.is_placeholder:
        return value.model_copy(
            update={
                "field_key": "",
                "label": "",
                "semantic_group": "",
                "field_type": "text",
                "person_role": "",
                "party_role": "",
                "raw_person_role": "",
                "normalized_person_role": "",
            }
        )

    raw = (value.person_role or "").strip().upper()
    normalized = ROLE_ALIASES.get(raw, raw)
    return value.model_copy(
        update={
            "field_key": (value.field_key or "").strip(),
            "label": (value.label or "").strip(),
            "semantic_group": (value.semantic_group or "").strip(),
            "person_role": normalized,
            "party_role": (value.party_role or "").strip(),
            "raw_person_role": raw,
            "normalized_person_role": normalized,
        }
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
    started = time.perf_counter()
    logger.info("[TP] modal_call_start candidates=%s", len(candidates))
    try:
        raw = await asyncio.wait_for(
            cls().predict_candidates.remote.aio([c.model_dump() for c in candidates]),
            timeout=s.template_parser_qwen_v5_timeout_seconds,
        )
    except TimeoutError as exc:
        elapsed = time.perf_counter() - started
        logger.error(
            "[TP] modal_timeout candidates=%s elapsed_s=%.3f timeout_s=%s",
            len(candidates),
            elapsed,
            s.template_parser_qwen_v5_timeout_seconds,
        )
        raise ModalTemplateParserTimeout(
            f"Qwen V5 Modal timed out after {elapsed:.1f}s "
            f"for {len(candidates)} candidates"
        ) from exc
    except Exception as exc:
        elapsed = time.perf_counter() - started
        logger.exception(
            "[TP] modal_error candidates=%s elapsed_s=%.3f", len(candidates), elapsed
        )
        raise ModalTemplateParserError(f"TemplateParser V5 Modal failed: {exc}") from exc

    # Kiểm TỪNG HÀNG. List comprehension trần ở đây là đúng cái bug fail-fast của server chỉ
    # dời lên một tầng: một hàng không qua được `TemplatePrediction` là mất trắng cả lô. Hàng
    # hỏng được biến thành một dự đoán mang `error` để phía trên còn định tuyến sang DeepSeek.
    parsed: list[TemplatePrediction] = []
    for i, v in enumerate(raw):
        try:
            parsed.append(normalize_prediction(TemplatePrediction.model_validate(v)))
        except Exception as exc:
            logger.warning("[TP] client_row_invalid index=%s err=%s", i, exc)
            parsed.append(
                TemplatePrediction(
                    is_placeholder=False,
                    error=f"client_validation: {exc}",
                    raw_output=json.dumps(v, ensure_ascii=False)[:300]
                    if isinstance(v, (dict, list))
                    else str(v)[:300],
                )
            )

    elapsed = time.perf_counter() - started
    logger.info(
        "[TP] modal_call_done candidates=%s predictions=%s elapsed_s=%.3f",
        len(candidates),
        len(parsed),
        elapsed,
    )
    if len(parsed) != len(candidates):
        raise ModalTemplateParserError(
            f"Modal returned {len(parsed)} predictions for {len(candidates)} candidates"
        )
    return parsed


async def health_modal() -> dict[str, Any]:
    cls = await asyncio.to_thread(_modal_class)
    return await cls().health.remote.aio()
