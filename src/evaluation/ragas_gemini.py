"""Ragas LLM-as-Judge adapter using Gemini, loaded only for online evaluation."""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Any

RAGAS_IMPLEMENTED_METRICS = ("faithfulness", "answer_accuracy")
RAGAS_EXTENSION_METRICS = ("answer_relevancy", "context_precision", "context_recall")
RAGAS_METRIC_KEYS = {
    "faithfulness": "ragas_faithfulness",
    "answer_accuracy": "ragas_answer_accuracy",
}
RESUMABLE_EXTERNAL_QUOTA_BLOCKER = "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"

MetricJudge = Callable[..., Awaitable[Any]]
JudgeFactory = Callable[[str], MetricJudge]
SafeEventCallback = Callable[[dict[str, Any]], None]
MetricCheckpointCallback = Callable[[str, float, dict[str, float]], None]


@dataclass
class _GeminiKeyEntry:
    slot: int
    key: str = field(repr=False)
    exhausted: bool = False
    invalid: bool = False
    activated: bool = False


class GeminiKeyPool:
    """In-memory, benchmark-only Gemini credential rotation.

    Secret values are deliberately excluded from public properties and repr output. A fresh
    pool is built on every CLI invocation so keys added to ``.env`` are discovered on resume.
    """

    _NUMBERED_KEY = re.compile(r"GEMINI_API_KEY_(\d+)$")

    def __init__(
        self,
        entries: Sequence[tuple[int, str]],
        *,
        environ: MutableMapping[str, str] | None = None,
    ) -> None:
        self._entries = [_GeminiKeyEntry(slot=slot, key=key) for slot, key in entries]
        self._index = 0 if self._entries else None
        self._environ = environ if environ is not None else os.environ
        self._used_slots: set[int] = set()

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        target_environ: MutableMapping[str, str] | None = None,
    ) -> GeminiKeyPool:
        source = environ if environ is not None else os.environ
        numbered: list[tuple[int, str]] = []
        for name, value in source.items():
            match = cls._NUMBERED_KEY.fullmatch(name)
            if match and value.strip():
                numbered.append((int(match.group(1)), value.strip()))
        numbered.sort(key=lambda item: item[0])

        candidates = list(numbered)
        next_slot = max((slot for slot, _ in numbered), default=0) + 1
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            value = str(source.get(name) or "").strip()
            if value:
                candidates.append((next_slot, value))
                next_slot += 1

        deduplicated: list[tuple[int, str]] = []
        seen: set[str] = set()
        for slot, key in candidates:
            if key in seen:
                continue
            seen.add(key)
            deduplicated.append((slot, key))
        return cls(deduplicated, environ=target_environ)

    def __repr__(self) -> str:
        return (
            f"GeminiKeyPool(total_keys={self.total_keys}, used_count={self.used_count}, "
            f"exhausted_count={self.exhausted_count}, invalid_count={self.invalid_count})"
        )

    @property
    def total_keys(self) -> int:
        return len(self._entries)

    @property
    def used_count(self) -> int:
        return len(self._used_slots)

    @property
    def exhausted_count(self) -> int:
        return sum(entry.exhausted for entry in self._entries)

    @property
    def invalid_count(self) -> int:
        return sum(entry.invalid for entry in self._entries)

    @property
    def active_slot(self) -> int | None:
        entry = self._active_entry()
        return entry.slot if entry else None

    @property
    def all_unavailable(self) -> bool:
        return not any(not entry.exhausted and not entry.invalid for entry in self._entries)

    def summary(self) -> dict[str, int]:
        return {
            "total_keys": self.total_keys,
            "used_count": self.used_count,
            "exhausted_count": self.exhausted_count,
            "invalid_count": self.invalid_count,
        }

    def activate_current(self) -> tuple[str, int, bool] | None:
        entry = self._active_entry()
        if entry is None:
            return None
        self._environ["GOOGLE_API_KEY"] = entry.key
        self._environ["GEMINI_API_KEY"] = entry.key
        newly_activated = not entry.activated
        entry.activated = True
        self._used_slots.add(entry.slot)
        return entry.key, entry.slot, newly_activated

    def mark_exhausted(self) -> None:
        entry = self._active_entry()
        if entry:
            entry.exhausted = True

    def mark_invalid(self) -> None:
        entry = self._active_entry()
        if entry:
            entry.invalid = True

    def rotate(self) -> tuple[int, int] | None:
        current = self._entries[self._index] if self._index is not None else None
        from_slot = current.slot if current else None
        start = (self._index + 1) if self._index is not None else 0
        for index in range(start, len(self._entries)):
            entry = self._entries[index]
            if entry.exhausted or entry.invalid:
                continue
            self._index = index
            if from_slot is None:
                return None
            return from_slot, entry.slot
        self._index = None
        return None

    def redact(self, text: str) -> str:
        redacted = text
        for entry in self._entries:
            redacted = redacted.replace(entry.key, "[REDACTED]")
        redacted = re.sub(
            r"(?i)(authorization|api[_-]?key)\s*[:=]\s*\S+",
            r"\1=[REDACTED]",
            redacted,
        )
        return redacted

    def _active_entry(self) -> _GeminiKeyEntry | None:
        if self._index is None:
            return None
        entry = self._entries[self._index]
        if entry.exhausted or entry.invalid:
            return None
        return entry


def _score_value(result: Any) -> float:
    value = getattr(result, "value", result)
    return float(value)


async def judge_rag_case(
    *, question: str, answer: str, contexts: list[str], reference: str
) -> dict[str, float]:
    """Compatibility aggregate; the resumable runner calls metrics independently."""

    return {
        "ragas_faithfulness": await judge_rag_metric(
            metric_name="faithfulness",
            question=question,
            answer=answer,
            contexts=contexts,
            reference=reference,
        ),
        "ragas_answer_accuracy": await judge_rag_metric(
            metric_name="answer_accuracy",
            question=question,
            answer=answer,
            contexts=contexts,
            reference=reference,
        ),
    }


def build_gemini_metric_judge(api_key: str) -> MetricJudge:
    """Construct one judge client for the active in-memory key."""

    try:
        from openai import AsyncOpenAI
        from ragas.llms import llm_factory
        from ragas.metrics.collections import AnswerAccuracy, Faithfulness
    except ImportError as exc:
        raise RuntimeError("Install ragas and openai before running the Gemini judge") from exc

    model_name = os.getenv("EVALUATION_GEMINI_MODEL", "gemini-2.0-flash")
    max_tokens = int(os.getenv("EVALUATION_GEMINI_MAX_TOKENS", "8192"))
    timeout_seconds = float(os.getenv("EVALUATION_GEMINI_TIMEOUT_SECONDS", "120"))
    client = AsyncOpenAI(
        api_key=api_key,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        timeout=timeout_seconds,
        max_retries=0,
    )
    llm = llm_factory(
        model_name,
        provider="openai",
        client=client,
        max_tokens=max_tokens,
    )

    async def score(
        *, metric_name: str, question: str, answer: str, contexts: list[str], reference: str
    ) -> float:
        if metric_name == "faithfulness":
            result = await Faithfulness(llm=llm).ascore(
                user_input=question,
                response=answer,
                retrieved_contexts=contexts,
            )
        elif metric_name == "answer_accuracy":
            result = await AnswerAccuracy(llm=llm).ascore(
                user_input=question,
                response=answer,
                reference=reference,
            )
        else:
            raise ValueError(f"unsupported RAGAS metric: {metric_name}")
        return _score_value(result)

    return score


async def judge_rag_metric(
    *, metric_name: str, question: str, answer: str, contexts: list[str], reference: str
) -> float:
    """Compatibility entry point that builds a client from the active environment key."""

    google_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
    if not google_key:
        raise RuntimeError("GOOGLE_API_KEY or GEMINI_API_KEY is required for the Gemini judge")
    judge = build_gemini_metric_judge(google_key)
    return await judge(
        metric_name=metric_name,
        question=question,
        answer=answer,
        contexts=contexts,
        reference=reference,
    )


def _is_retryable(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".casefold()
    return any(
        marker in text
        for marker in (
            "timeout",
            "temporarily unavailable",
            "connection reset",
            "connection aborted",
            "503",
            "502",
            "500",
        )
    )


def _is_quota_exhaustion(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".casefold()
    return any(
        marker in text
        for marker in (
            "resource exhausted",
            "resource_exhausted",
            "quota exceeded",
            "quota exhaustion",
            "billing quota",
            "rate limit",
            "rate_limit",
            "daily quota",
            "free-tier",
            "free tier",
            "429",
        )
    )


def _is_invalid_credential(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".casefold()
    return any(
        marker in text
        for marker in (
            "invalid api key",
            "api key not valid",
            "api_key_invalid",
            "revoked key",
            "unauthorized credential",
            "unauthenticated",
            "http 401",
            "status 401",
        )
    )


def _safe_error(exc: Exception | None, key_pool: GeminiKeyPool | None) -> str:
    if exc is None:
        return "unknown error"
    message = f"{type(exc).__name__}: {exc}"
    return key_pool.redact(message) if key_pool else message


async def _call_metric_judge(
    judge: Callable[..., Awaitable[Any]],
    *,
    metric_name: str,
    question: str,
    answer: str,
    contexts: list[str],
    reference: str,
) -> float:
    """Support the metric callback and the legacy aggregate callback used by older tests."""

    kwargs = {
        "metric_name": metric_name,
        "question": question,
        "answer": answer,
        "contexts": contexts,
        "reference": reference,
    }
    try:
        parameters = inspect.signature(judge).parameters
    except (TypeError, ValueError):
        parameters = {}
    if "metric_name" not in parameters and not any(
        value.kind == inspect.Parameter.VAR_KEYWORD for value in parameters.values()
    ):
        kwargs.pop("metric_name")
    result = await judge(**kwargs)
    if isinstance(result, dict):
        return _score_value(result[RAGAS_METRIC_KEYS[metric_name]])
    return _score_value(result)


async def judge_rag_case_safe(
    *,
    question: str,
    answer: str,
    contexts: list[str],
    reference: str,
    enabled: bool = False,
    max_attempts: int = 3,
    base_delay_seconds: float = 1.0,
    judge: MetricJudge | None = None,
    judge_factory: JudgeFactory = build_gemini_metric_judge,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    completed_metrics: dict[str, float] | None = None,
    quota_calls_paused: bool = False,
    key_pool: GeminiKeyPool | None = None,
    event_callback: SafeEventCallback | None = None,
    checkpoint_callback: MetricCheckpointCallback | None = None,
    case_id: str | None = None,
    variant: str | None = None,
) -> dict[str, Any]:
    """Opt-in judge with same-key retries, key rotation and per-metric durability hooks.

    Disabled is the default and returns an explicit skipped record. Token and cost fields
    remain ``None`` because the current Ragas adapter does not expose trustworthy per-call
    usage. Extension metrics are declared but never fabricated.
    """

    model_name = os.getenv("EVALUATION_GEMINI_MODEL", "gemini-2.0-flash")
    base = {
        "enabled": enabled,
        "judge_provider": "google",
        "judge_model": model_name,
        "judge_max_tokens": int(os.getenv("EVALUATION_GEMINI_MAX_TOKENS", "8192")),
        "judge_timeout_seconds": float(
            os.getenv("EVALUATION_GEMINI_TIMEOUT_SECONDS", "120")
        ),
        "implemented_metrics": list(RAGAS_IMPLEMENTED_METRICS),
        "unavailable_metrics": list(RAGAS_EXTENSION_METRICS),
        "token_usage": None,
        "estimated_cost_usd": None,
    }

    def pool_metadata() -> dict[str, int] | None:
        return key_pool.summary() if key_pool else None

    def emit(event: str, **details: Any) -> None:
        if event_callback:
            event_callback(
                {
                    "event": event,
                    **({"case_id": case_id} if case_id else {}),
                    **({"variant": variant} if variant else {}),
                    **details,
                }
            )

    def result_base() -> dict[str, Any]:
        return {**base, "key_pool": pool_metadata()}

    if not enabled:
        return {
            **result_base(),
            "status": "skipped",
            "reason": "ragas_disabled",
            "attempts": 0,
            "latency_ms": 0.0,
            "metrics": {},
            "error": None,
        }
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    if judge is None and key_pool is None:
        key_pool = GeminiKeyPool.from_environment()

    started = time.perf_counter()
    metrics = dict(completed_metrics or {})
    completed_before_resume = sorted(metrics)
    if quota_calls_paused:
        return {
            **result_base(),
            "status": RESUMABLE_EXTERNAL_QUOTA_BLOCKER,
            "reason": "judge_calls_paused_after_quota_exhaustion",
            "attempts": 0,
            "latency_ms": 0.0,
            "metrics": metrics,
            "completed_metrics": sorted(metrics),
            "failed_metric": None,
            "last_completed_metric": sorted(metrics)[-1] if metrics else None,
            "resumed_after_quota_or_key_rotation": bool(completed_before_resume),
            "error": None,
        }

    if judge is None and (key_pool is None or key_pool.total_keys == 0):
        return {
            **result_base(),
            "status": RESUMABLE_EXTERNAL_QUOTA_BLOCKER,
            "reason": "no_gemini_keys_available",
            "attempts": 0,
            "latency_ms": 0.0,
            "metrics": metrics,
            "completed_metrics": sorted(metrics),
            "failed_metric": next(
                (name for name, key in RAGAS_METRIC_KEYS.items() if key not in metrics),
                None,
            ),
            "last_completed_metric": sorted(metrics)[-1] if metrics else None,
            "resumed_after_quota_or_key_rotation": bool(completed_before_resume),
            "error": "Gemini key pool is empty",
        }

    total_attempts = 0
    active_judge = judge
    active_client_slot: int | None = None
    for metric_name, metric_key in RAGAS_METRIC_KEYS.items():
        if metric_key in metrics:
            continue
        last_error: Exception | None = None
        attempts_on_key = 0
        while True:
            if judge is None:
                assert key_pool is not None
                activated = key_pool.activate_current()
                if activated is None:
                    break
                active_key, active_slot, newly_activated = activated
                if newly_activated:
                    emit("gemini_key_activated", key_slot=active_slot)
                if active_judge is None or active_client_slot != active_slot:
                    active_judge = judge_factory(active_key)
                    active_client_slot = active_slot

            assert active_judge is not None
            total_attempts += 1
            attempts_on_key += 1
            try:
                score = await _call_metric_judge(
                    active_judge,
                    metric_name=metric_name,
                    question=question,
                    answer=answer,
                    contexts=contexts,
                    reference=reference,
                )
            except Exception as exc:
                last_error = exc
                if key_pool and (_is_quota_exhaustion(exc) or _is_invalid_credential(exc)):
                    from_slot = key_pool.active_slot
                    if _is_quota_exhaustion(exc):
                        key_pool.mark_exhausted()
                        emit(
                            "gemini_key_quota_exhausted",
                            key_slot=from_slot,
                            metric=metric_name,
                        )
                    else:
                        key_pool.mark_invalid()
                        emit(
                            "gemini_key_invalid",
                            key_slot=from_slot,
                            metric=metric_name,
                        )
                    rotation = key_pool.rotate()
                    active_judge = None
                    active_client_slot = None
                    attempts_on_key = 0
                    if rotation is None:
                        break
                    emit(
                        "gemini_key_rotated",
                        from_slot=rotation[0],
                        to_slot=rotation[1],
                        metric=metric_name,
                    )
                    continue
                if attempts_on_key >= max_attempts or not _is_retryable(exc):
                    break
                await sleep(base_delay_seconds * (2 ** (attempts_on_key - 1)))
            else:
                metrics[metric_key] = score
                if checkpoint_callback:
                    checkpoint_callback(metric_key, score, dict(metrics))
                break
        if metric_key in metrics:
            continue
        credential_error = bool(
            last_error
            and (_is_quota_exhaustion(last_error) or _is_invalid_credential(last_error))
        )
        credential_blocker = credential_error and (
            key_pool is None or key_pool.all_unavailable
        )
        status = RESUMABLE_EXTERNAL_QUOTA_BLOCKER if credential_blocker else "error"
        return {
            **result_base(),
            "status": status,
            "reason": (
                "external_judge_quota_or_key_exhausted"
                if status == RESUMABLE_EXTERNAL_QUOTA_BLOCKER
                else "judge_metric_failed"
            ),
            "attempts": total_attempts,
            "latency_ms": (time.perf_counter() - started) * 1000.0,
            "metrics": metrics,
            "completed_metrics": sorted(metrics),
            "failed_metric": metric_name,
            "last_completed_metric": sorted(metrics)[-1] if metrics else None,
            "resumed_after_quota_or_key_rotation": bool(completed_before_resume),
            "error": (
                "All configured Gemini credentials are exhausted or invalid"
                if credential_blocker
                else _safe_error(last_error, key_pool)
            ),
        }

    return {
        **result_base(),
        "status": "ok",
        "attempts": total_attempts,
        "latency_ms": (time.perf_counter() - started) * 1000.0,
        "metrics": metrics,
        "completed_metrics": sorted(metrics),
        "failed_metric": None,
        "last_completed_metric": sorted(metrics)[-1] if metrics else None,
        "resumed_after_quota_or_key_rotation": bool(completed_before_resume),
        "error": None,
    }
