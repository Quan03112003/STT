"""Central deterministic quality gate for raw realtime PhoWhisper hypotheses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from src.services.live_transcript_stability import (
    KNOWN_WHISPER_HALLUCINATIONS,
    evaluate_partial_stability,
    is_suspicious_repetition,
    normalize_hypothesis,
)
from src.services.streaming_asr_config import StreamingASRConfig


@dataclass(frozen=True)
class ASRResult:
    text: str
    no_speech_prob: float | None = None
    avg_logprob: float | None = None
    compression_ratio: float | None = None
    min_word_probability: float | None = None
    mean_word_probability: float | None = None
    words: tuple[dict, ...] = field(default_factory=tuple)
    raw: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ASRQualityDecision:
    state: Literal["drop", "recognizing", "stable_partial", "final"]
    text: str
    reason: str
    evidence: dict


def coerce_asr_result(value: ASRResult | dict | str | object) -> ASRResult:
    """Keep local/test backends compatible while preserving Modal quality metadata."""
    if isinstance(value, ASRResult):
        return value
    if isinstance(value, str):
        return ASRResult(value.strip())
    if isinstance(value, dict):
        words = tuple(value.get("words") or ())
        text = str(value.get("text") or "").strip()
        probabilities = [
            float(word["probability"])
            for word in words
            if word.get("probability") is not None
        ]
        quality = value.get("quality") or {}
        return ASRResult(
            text=text,
            no_speech_prob=quality.get("no_speech_prob"),
            avg_logprob=quality.get("avg_logprob"),
            compression_ratio=quality.get("compression_ratio"),
            min_word_probability=(min(probabilities) if probabilities else None),
            mean_word_probability=(
                sum(probabilities) / len(probabilities) if probabilities else None
            ),
            words=words,
            raw=value,
        )
    text = str(getattr(value, "text", value) or "").strip()
    return ASRResult(text=text)


def _known_phrase(text: str) -> bool:
    normalized = " ".join(normalize_hypothesis(text))
    return any(phrase in normalized for phrase in KNOWN_WHISPER_HALLUCINATIONS)


def evaluate_asr_quality(
    result: ASRResult | dict | str | object,
    *,
    previous_text: str,
    speech_context_seconds: float,
    speech_ratio: float,
    is_final: bool,
    config: StreamingASRConfig,
) -> ASRQualityDecision:
    """Classify raw decoder output without changing Curator or canonical business logic."""
    result = coerce_asr_result(result)
    text = result.text.strip()
    gate = config.quality_gate
    evidence = {
        "speech_ratio": round(speech_ratio, 3),
        "speech_context_seconds": round(speech_context_seconds, 3),
        "no_speech_prob": result.no_speech_prob,
        "avg_logprob": result.avg_logprob,
        "compression_ratio": result.compression_ratio,
        "min_word_probability": result.min_word_probability,
        "mean_word_probability": result.mean_word_probability,
    }
    if not text:
        return ASRQualityDecision("drop" if is_final else "recognizing", "", "empty", evidence)

    repetitive = is_suspicious_repetition(text)
    hard_decoder_failure = (
        result.avg_logprob is not None and result.avg_logprob <= gate.hard_avg_logprob
    ) or (
        result.compression_ratio is not None
        and result.compression_ratio >= gate.max_compression_ratio
    )
    weak_decoder = (
        result.no_speech_prob is not None
        and result.no_speech_prob >= gate.high_no_speech_prob
        and result.avg_logprob is not None
        and result.avg_logprob <= gate.weak_avg_logprob
    ) or (
        result.min_word_probability is not None
        and result.min_word_probability < gate.min_word_probability
    )
    weak_acoustics = speech_ratio < gate.weak_speech_ratio
    known_phrase = _known_phrase(text)

    if repetitive:
        return ASRQualityDecision("drop" if is_final else "recognizing", "", "repetition", evidence)
    if hard_decoder_failure and (weak_acoustics or not is_final):
        return ASRQualityDecision(
            "drop" if is_final else "recognizing", "", "hard_decoder_failure", evidence
        )
    if known_phrase and weak_acoustics and weak_decoder:
        return ASRQualityDecision(
            "drop" if is_final else "recognizing",
            "",
            "known_phrase_with_weak_evidence",
            evidence,
        )
    if is_final:
        # Final is deliberately less aggressive: genuine speech survives imperfect
        # confidence unless silence/garbage evidence agrees across multiple signals.
        if weak_acoustics and weak_decoder:
            return ASRQualityDecision("drop", "", "weak_final_evidence", evidence)
        return ASRQualityDecision("final", text, "accepted_final", evidence)

    stability = evaluate_partial_stability(
        previous_text,
        text,
        speech_context_seconds=speech_context_seconds,
        speech_ratio=speech_ratio,
        require_consecutive=config.partial.require_consecutive_hypotheses,
    )
    evidence.update(
        {
            "similarity": stability.similarity,
            "prefix_agreement": stability.prefix_agreement,
            "token_overlap": stability.token_overlap,
        }
    )
    if not stability.visible or (weak_acoustics and weak_decoder):
        return ASRQualityDecision("recognizing", "", stability.reason, evidence)
    return ASRQualityDecision("stable_partial", text, stability.reason, evidence)
