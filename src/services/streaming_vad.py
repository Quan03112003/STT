"""Silero-first speech evidence for realtime chunks."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from src.services.streaming_asr_config import StreamingVADConfig
from src.services.streaming_silence import compute_audio_rms_db, detect_speech_and_silence


@dataclass(frozen=True)
class SpeechEvidence:
    engine: str
    is_speech: bool
    speech_ratio: float
    speech_duration_ms: int
    leading_silence_ms: int
    trailing_silence_ms: int
    rms_db: float

    @property
    def pure_silence(self) -> bool:
        return not self.is_speech


def _silero_speech_evidence(
    audio: np.ndarray,
    *,
    sample_rate: int,
    config: StreamingVADConfig,
) -> SpeechEvidence:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    duration_ms = round(len(pcm) * 1000 / sample_rate) if len(pcm) else 0
    rms_db = compute_audio_rms_db(pcm, sample_rate=sample_rate)
    # Absolute silence is a cheap pre-filter only. Anything above it is still decided
    # by Silero, so keyboard/fan energy cannot become authoritative speech by itself.
    if not len(pcm) or rms_db < config.rms_prefilter_db:
        return SpeechEvidence("silero", False, 0.0, 0, duration_ms, duration_ms, rms_db)

    timestamps = get_speech_timestamps(
        pcm,
        VadOptions(
            threshold=config.threshold,
            neg_threshold=config.neg_threshold,
            min_speech_duration_ms=config.min_speech_ms,
            # Boundary is tracked across transport chunks by the worker. Within a chunk,
            # a short silence must stay inside the same speech evidence window.
            min_silence_duration_ms=config.end_of_speech_silence_ms,
            speech_pad_ms=0,
        ),
        sampling_rate=sample_rate,
    )
    speech_samples = sum(max(0, int(item["end"]) - int(item["start"])) for item in timestamps)
    speech_ms = round(speech_samples * 1000 / sample_rate)
    is_speech = bool(timestamps and speech_ms >= config.min_speech_ms)
    first = int(timestamps[0]["start"]) if timestamps else len(pcm)
    last = int(timestamps[-1]["end"]) if timestamps else 0
    return SpeechEvidence(
        "silero",
        is_speech,
        speech_samples / max(1, len(pcm)),
        speech_ms if is_speech else 0,
        round(first * 1000 / sample_rate),
        round((len(pcm) - last) * 1000 / sample_rate),
        rms_db,
    )


def detect_streaming_speech(
    audio: np.ndarray,
    *,
    sample_rate: int,
    config: StreamingVADConfig,
) -> SpeechEvidence:
    """Return speech evidence; RMS mode exists only as an explicit replay baseline."""
    if config.engine == "rms":
        result = detect_speech_and_silence(
            audio,
            sample_rate=sample_rate,
            threshold_db=-42.0,
            pause_ms=config.end_of_speech_silence_ms,
            min_speech_ms=config.min_speech_ms,
        )
        return SpeechEvidence(
            "rms",
            not bool(result["pure_silence"]),
            float(result["speech_ratio"]),
            int(result["speech_duration_ms"]),
            int(result["leading_silence_ms"]),
            int(result["trailing_silence_ms"]),
            float(result["rms_db"]),
        )
    if config.engine != "silero":
        raise ValueError(f"Unsupported streaming VAD engine: {config.engine}")
    return _silero_speech_evidence(audio, sample_rate=sample_rate, config=config)
