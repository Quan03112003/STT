"""Deterministic display gate for realtime PhoWhisper partial hypotheses."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

MIN_STABLE_SPEECH_SECONDS = 1.5
STRONG_FIRST_HYPOTHESIS_SECONDS = 5.0
KNOWN_WHISPER_HALLUCINATIONS = {
    "cảm ơn các bạn đã xem",
    "cảm ơn các bạn đã theo dõi",
    "cảm ơn và hẹn gặp lại",
    "xin chào và hẹn gặp lại",
    "hãy đăng ký kênh",
}


@dataclass(frozen=True)
class PartialStabilityDecision:
    visible: bool
    reason: str
    similarity: float = 0.0
    prefix_agreement: float = 0.0
    token_overlap: float = 0.0


def normalize_hypothesis(text: str) -> list[str]:
    """Normalize punctuation/case while preserving Vietnamese word boundaries."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)


def is_suspicious_repetition(text: str) -> bool:
    """Flag highly repetitive low-information partials, not ordinary "alo alo"."""
    tokens = normalize_hypothesis(text)
    if not tokens:
        return True
    if len(tokens) < 4:
        return False
    counts = Counter(tokens)
    most_common = counts.most_common(1)[0][1]
    return most_common >= 4 and len(counts) / len(tokens) <= 0.4


def evaluate_partial_stability(
    previous_text: str,
    current_text: str,
    *,
    speech_context_seconds: float,
    speech_ratio: float | None = None,
    require_consecutive: bool = True,
) -> PartialStabilityDecision:
    """Decide whether a non-final hypothesis is trustworthy enough to display."""
    if speech_context_seconds < MIN_STABLE_SPEECH_SECONDS:
        return PartialStabilityDecision(False, "insufficient_speech_context")
    if is_suspicious_repetition(current_text):
        return PartialStabilityDecision(False, "suspicious_repetition")

    previous = normalize_hypothesis(previous_text)
    current = normalize_hypothesis(current_text)
    if len(current) <= 1:
        return PartialStabilityDecision(False, "low_information")

    normalized_text = " ".join(current)
    known_hallucination = any(
        phrase in normalized_text for phrase in KNOWN_WHISPER_HALLUCINATIONS
    )
    if known_hallucination and speech_ratio is not None and speech_ratio < 0.6:
        return PartialStabilityDecision(False, "known_phrase_with_weak_acoustics")

    if not previous:
        if require_consecutive:
            return PartialStabilityDecision(False, "needs_consecutive_hypothesis")
        strong_first_hypothesis = (
            speech_context_seconds >= STRONG_FIRST_HYPOTHESIS_SECONDS
            and len(current) >= 4
            and speech_ratio is not None
            and speech_ratio >= 0.65
        )
        return PartialStabilityDecision(
            strong_first_hypothesis,
            (
                "sufficient_context_and_acoustics"
                if strong_first_hypothesis
                else "needs_consecutive_hypothesis"
            ),
        )
    if not current:
        return PartialStabilityDecision(False, "needs_consecutive_hypothesis")

    common_prefix = 0
    for old_token, new_token in zip(previous, current):
        if old_token != new_token:
            break
        common_prefix += 1
    prefix_agreement = common_prefix / max(1, min(len(previous), len(current)))
    token_overlap = len(set(previous) & set(current)) / max(
        1, min(len(set(previous)), len(set(current)))
    )
    similarity = SequenceMatcher(None, previous, current).ratio()

    compatible_growth = common_prefix >= 2 and prefix_agreement >= 0.6
    compatible_revision = similarity >= 0.62 and token_overlap >= 0.6
    visible = compatible_growth or compatible_revision
    return PartialStabilityDecision(
        visible,
        "compatible_hypotheses" if visible else "hypothesis_changed",
        round(similarity, 3),
        round(prefix_agreement, 3),
        round(token_overlap, 3),
    )
