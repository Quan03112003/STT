"""Metric helpers để sinh bảng Evaluation Strategy của leader.

Không gọi LLM, DB hay business logic.
Các metric semantic chỉ được tính khi có human-gold/judge labels thật.
"""

from __future__ import annotations

from statistics import fmean
from typing import Any


def safe_ratio(numerator: int | float, denominator: int | float) -> float | None:
    if not denominator:
        return None
    return float(numerator) / float(denominator)


def rag_semantic_metrics(cases: list[dict[str, Any]]) -> dict[str, float | int | None]:
    """Tính Faithfulness và Unsupported Claim Rate từ claim labels.

    Format:
    {
      "claims": [
        {"text": "...", "supported": true},
        {"text": "...", "supported": false}
      ]
    }

    `supported` phải do human reviewer hoặc judge đã được chấp nhận gán nhãn.
    """
    total = 0
    supported = 0
    unsupported = 0

    for case in cases:
        for claim in case.get("claims", []):
            value = claim.get("supported")
            if not isinstance(value, bool):
                continue

            total += 1
            if value:
                supported += 1
            else:
                unsupported += 1

    return {
        "labeled_claim_count": total,
        "faithfulness": safe_ratio(supported, total),
        "unsupported_claim_rate": safe_ratio(unsupported, total),
    }


def structural_integrity_score(curator_metrics: dict[str, Any]) -> float | None:
    """Structural Integrity strict.

    PASS chỉ khi:
    - one_to_one_mapping == 1
    - segment_count_match == 1
    - timestamp_integrity == 1
    """
    required = (
        curator_metrics.get("one_to_one_mapping"),
        curator_metrics.get("segment_count_match"),
        curator_metrics.get("timestamp_integrity"),
    )

    if any(value is None for value in required):
        return None

    return float(all(float(value) >= 1.0 for value in required))


def mean_available(values: list[float | None]) -> float | None:
    valid = [float(value) for value in values if value is not None]
    return fmean(valid) if valid else None


def percentile(values: list[float], q: float) -> float | None:
    """Percentile tuyến tính, q trong [0, 1]."""
    if not values:
        return None

    if not 0 <= q <= 1:
        raise ValueError("q must be between 0 and 1")

    ordered = sorted(float(value) for value in values)

    if len(ordered) == 1:
        return ordered[0]

    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    fraction = position - low

    return ordered[low] + (ordered[high] - ordered[low]) * fraction


def langfuse_summary(
    traces: list[dict[str, Any]],
) -> dict[str, int | float | None]:
    """Tính Trace count, Failed traces và p95 LLM latency.

    Trace JSON tối thiểu:

    {
      "id": "...",
      "status": "success",
      "llm_latency_ms": 1234
    }

    Có thể dùng `latency_ms` thay cho `llm_latency_ms`.
    """
    if not traces:
        return {
            "trace_count": None,
            "failed_traces": None,
            "p95_llm_latency_ms": None,
        }

    failed = 0
    latencies: list[float] = []

    for trace in traces:
        status = str(trace.get("status", "")).casefold()

        if (
            status in {"failed", "failure", "error"}
            or bool(trace.get("failed", False))
        ):
            failed += 1

        latency = trace.get("llm_latency_ms", trace.get("latency_ms"))

        if isinstance(latency, (int, float)):
            latencies.append(float(latency))

    return {
        "trace_count": len(traces),
        "failed_traces": failed,
        "p95_llm_latency_ms": percentile(latencies, 0.95),
    }
