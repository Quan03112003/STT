"""Central, environment-tunable profile for realtime PhoWhisper.

Transport cadence, utterance segmentation, decoder settings, and display quality are
kept together so replay benchmarks can change one controlled variable at a time.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().casefold() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class StreamingVADConfig:
    engine: str = "silero"
    threshold: float = 0.5
    neg_threshold: float = 0.35
    end_of_speech_silence_ms: int = 1200
    speech_pad_ms: int = 200
    min_speech_ms: int = 300
    rms_prefilter_db: float = -55.0


@dataclass(frozen=True)
class StreamingPartialConfig:
    min_context_ms: int = 5000
    update_interval_ms: int = 2000
    max_context_ms: int = 8000
    require_consecutive_hypotheses: bool = True


@dataclass(frozen=True)
class StreamingDecoderConfig:
    language: str = "vi"
    task: str = "transcribe"
    beam_size: int = 5
    temperature: float = 0.0
    condition_on_previous_text: bool = False
    no_speech_threshold: float = 0.6
    log_prob_threshold: float = -1.0
    compression_ratio_threshold: float = 2.4
    repetition_penalty: float = 1.05
    no_repeat_ngram_size: int = 0
    hotwords: str = "VinaVoice PhoWhisper Redis Modal Curator TemplateParser RAG"


@dataclass(frozen=True)
class StreamingQualityGateConfig:
    weak_speech_ratio: float = 0.35
    strong_speech_ratio: float = 0.60
    high_no_speech_prob: float = 0.75
    weak_avg_logprob: float = -0.85
    hard_avg_logprob: float = -1.50
    max_compression_ratio: float = 2.8
    min_word_probability: float = 0.25


@dataclass(frozen=True)
class StreamingASRConfig:
    transport_chunk_ms: int = 500
    # Disabled by default: partial refresh is not an utterance boundary. A deployment
    # may set a very large emergency cap, but normal finalization is silence/END only.
    emergency_max_utterance_ms: int = 0
    vad: StreamingVADConfig = field(default_factory=StreamingVADConfig)
    partial: StreamingPartialConfig = field(default_factory=StreamingPartialConfig)
    decoder: StreamingDecoderConfig = field(default_factory=StreamingDecoderConfig)
    quality_gate: StreamingQualityGateConfig = field(
        default_factory=StreamingQualityGateConfig
    )


def load_streaming_asr_config() -> StreamingASRConfig:
    """Load the benchmarkable profile once per worker process."""
    vad = StreamingVADConfig(
        engine=os.getenv("STREAMING_ASR_VAD_ENGINE", "silero"),
        threshold=float(os.getenv("STREAMING_ASR_VAD_THRESHOLD", "0.5")),
        neg_threshold=float(os.getenv("STREAMING_ASR_VAD_NEG_THRESHOLD", "0.35")),
        end_of_speech_silence_ms=int(
            os.getenv("STREAMING_ASR_END_SILENCE_MS", "1200")
        ),
        speech_pad_ms=int(os.getenv("STREAMING_ASR_SPEECH_PAD_MS", "200")),
        min_speech_ms=int(os.getenv("STREAMING_ASR_MIN_SPEECH_MS", "300")),
        rms_prefilter_db=float(os.getenv("STREAMING_ASR_RMS_PREFILTER_DB", "-55")),
    )
    partial = StreamingPartialConfig(
        min_context_ms=int(os.getenv("STREAMING_ASR_PARTIAL_MIN_CONTEXT_MS", "5000")),
        update_interval_ms=int(
            os.getenv("STREAMING_ASR_PARTIAL_UPDATE_INTERVAL_MS", "2000")
        ),
        max_context_ms=int(os.getenv("STREAMING_ASR_PARTIAL_MAX_CONTEXT_MS", "8000")),
        require_consecutive_hypotheses=_env_bool(
            "STREAMING_ASR_PARTIAL_REQUIRE_CONSECUTIVE", True
        ),
    )
    decoder = StreamingDecoderConfig(
        language=os.getenv("STREAMING_ASR_LANGUAGE", "vi"),
        task=os.getenv("STREAMING_ASR_TASK", "transcribe"),
        beam_size=int(os.getenv("STREAMING_ASR_BEAM_SIZE", "5")),
        temperature=float(os.getenv("STREAMING_ASR_TEMPERATURE", "0")),
        condition_on_previous_text=_env_bool(
            "STREAMING_ASR_CONDITION_ON_PREVIOUS_TEXT", False
        ),
        no_speech_threshold=float(
            os.getenv("STREAMING_ASR_NO_SPEECH_THRESHOLD", "0.6")
        ),
        log_prob_threshold=float(
            os.getenv("STREAMING_ASR_LOG_PROB_THRESHOLD", "-1.0")
        ),
        compression_ratio_threshold=float(
            os.getenv("STREAMING_ASR_COMPRESSION_RATIO_THRESHOLD", "2.4")
        ),
        repetition_penalty=float(
            os.getenv("STREAMING_ASR_REPETITION_PENALTY", "1.05")
        ),
        no_repeat_ngram_size=int(
            os.getenv("STREAMING_ASR_NO_REPEAT_NGRAM_SIZE", "0")
        ),
        hotwords=os.getenv(
            "STREAMING_ASR_HOTWORDS",
            "VinaVoice PhoWhisper Redis Modal Curator TemplateParser RAG",
        ),
    )
    quality = StreamingQualityGateConfig(
        weak_speech_ratio=float(
            os.getenv("STREAMING_ASR_GATE_WEAK_SPEECH_RATIO", "0.35")
        ),
        strong_speech_ratio=float(
            os.getenv("STREAMING_ASR_GATE_STRONG_SPEECH_RATIO", "0.60")
        ),
        high_no_speech_prob=float(
            os.getenv("STREAMING_ASR_GATE_HIGH_NO_SPEECH_PROB", "0.75")
        ),
        weak_avg_logprob=float(
            os.getenv("STREAMING_ASR_GATE_WEAK_AVG_LOGPROB", "-0.85")
        ),
        hard_avg_logprob=float(
            os.getenv("STREAMING_ASR_GATE_HARD_AVG_LOGPROB", "-1.50")
        ),
        max_compression_ratio=float(
            os.getenv("STREAMING_ASR_GATE_MAX_COMPRESSION_RATIO", "2.8")
        ),
        min_word_probability=float(
            os.getenv("STREAMING_ASR_GATE_MIN_WORD_PROBABILITY", "0.25")
        ),
    )
    return StreamingASRConfig(
        transport_chunk_ms=int(os.getenv("LIVE_AUDIO_TRANSPORT_MS", "500")),
        emergency_max_utterance_ms=int(
            os.getenv("STREAMING_ASR_EMERGENCY_MAX_UTTERANCE_MS", "0")
        ),
        vad=vad,
        partial=partial,
        decoder=decoder,
        quality_gate=quality,
    )


def with_benchmark_variant(
    config: StreamingASRConfig,
    *,
    beam_size: int | None = None,
    condition_on_previous_text: bool | None = None,
    vad_engine: str | None = None,
    partial_min_context_ms: int | None = None,
) -> StreamingASRConfig:
    """Return a controlled A/B profile without mutating production configuration."""
    return replace(
        config,
        vad=replace(config.vad, engine=vad_engine or config.vad.engine),
        partial=replace(
            config.partial,
            min_context_ms=(
                partial_min_context_ms
                if partial_min_context_ms is not None
                else config.partial.min_context_ms
            ),
        ),
        decoder=replace(
            config.decoder,
            beam_size=beam_size or config.decoder.beam_size,
            condition_on_previous_text=(
                condition_on_previous_text
                if condition_on_previous_text is not None
                else config.decoder.condition_on_previous_text
            ),
        ),
    )
