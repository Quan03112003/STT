from dataclasses import replace

import numpy as np

from src.services.streaming_asr_config import StreamingVADConfig
from src.services.streaming_vad import detect_streaming_speech


def test_absolute_silence_is_rejected_before_silero():
    result = detect_streaming_speech(
        np.zeros(16_000, dtype=np.float32),
        sample_rate=16_000,
        config=StreamingVADConfig(),
    )
    assert result.engine == "silero"
    assert result.is_speech is False
    assert result.speech_duration_ms == 0


def test_rms_engine_remains_available_only_as_replay_baseline():
    tone = np.ones(16_000, dtype=np.float32) * 0.1
    result = detect_streaming_speech(
        tone,
        sample_rate=16_000,
        config=replace(StreamingVADConfig(), engine="rms"),
    )
    assert result.engine == "rms"
    assert result.is_speech is True
