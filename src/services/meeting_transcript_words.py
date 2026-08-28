"""Chuẩn hoá word metadata PhoWhisper cho transcript canonical của Meeting."""

from __future__ import annotations

from typing import Any

from src.config import get_settings
from src.services.confidence_scorer import ConfidenceScorer


def build_canonical_segment_drafts(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gom word-level output thành segment nhưng vẫn giữ confidence/timestamp từng từ.

    Input đã dùng mốc tuyệt đối theo recording của cuộc họp. `p=None` được giữ nguyên,
    không suy diễn thành confidence thấp.
    """

    scorer = ConfidenceScorer(get_settings())
    output: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    start_ms = end_ms = 0

    def flush() -> None:
        nonlocal current
        if not current:
            return
        measured = [word["p"] for word in current if word["p"] is not None]
        confidence = min(measured) if measured else None
        output.append(
            {
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": " ".join(str(word["text"]) for word in current),
                "confidence": confidence,
                "needs_review": scorer.can_xem_lai(confidence),
                "words": [dict(word) for word in current],
            }
        )
        current = []

    for raw in words:
        text = str(raw.get("text") or "").strip()
        if not text:
            continue
        word_start = max(0, int(raw.get("start_ms") or 0))
        word_end = max(word_start, int(raw.get("end_ms") or word_start))
        probability = raw.get("p")
        word = {
            "text": text,
            "start_ms": word_start,
            "end_ms": word_end,
            "p": float(probability) if probability is not None else None,
        }
        if not current:
            start_ms = word_start
        current.append(word)
        end_ms = max(start_ms, word_end)
        joined = " ".join(str(item["text"]) for item in current)
        if text.endswith((".", "!", "?", "…")) or end_ms - start_ms >= 12_000 or len(joined) >= 240:
            flush()

    flush()
    return output
