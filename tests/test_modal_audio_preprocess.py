import numpy as np
import pytest

import modal_app


def _tone(*, amplitude: float = 0.02, dc: float = 0.0, seconds: float = 1.0) -> np.ndarray:
    t = np.arange(int(modal_app.SAMPLE_RATE * seconds), dtype=np.float32)
    return (
        dc
        + amplitude
        * np.sin(2 * np.pi * 440.0 * t / modal_app.SAMPLE_RATE)
    ).astype(np.float32)


def test_stt_preprocess_normalizes_without_changing_timestamps() -> None:
    audio = _tone(amplitude=0.01, dc=0.2, seconds=2.0)

    out = modal_app.prepare_audio_for_stt(audio)

    assert out.dtype == np.float32
    assert out.shape == audio.shape
    assert np.isfinite(out).all()
    assert abs(float(np.mean(out))) < 1e-5
    assert float(np.sqrt(np.mean(out * out))) > 0.01


def test_clean_stt_audio_skips_noise_reduction(monkeypatch) -> None:
    monkeypatch.setattr(modal_app, "estimate_noise_floor_db", lambda _audio: -60.0)
    monkeypatch.setattr(modal_app, "detect_background_music", lambda _audio: False)

    def should_not_run(**_kwargs):
        pytest.fail("clean audio must not be denoised")

    monkeypatch.setattr(modal_app.nr, "reduce_noise", should_not_run)

    out = modal_app.prepare_audio_for_stt(_tone())

    assert np.isfinite(out).all()


def test_noisy_stt_audio_uses_one_conservative_pass(monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(modal_app, "estimate_noise_floor_db", lambda _audio: -25.0)
    monkeypatch.setattr(modal_app, "detect_background_music", lambda _audio: False)
    monkeypatch.setattr(modal_app, "_bandpass_speech", lambda audio: audio)

    def fake_reduce_noise(**kwargs):
        calls.append(kwargs)
        return kwargs["y"]

    monkeypatch.setattr(modal_app.nr, "reduce_noise", fake_reduce_noise)

    modal_app.prepare_audio_for_stt(_tone())

    assert len(calls) == 1
    assert calls[0]["stationary"] is False
    assert calls[0]["prop_decrease"] == pytest.approx(0.55)


def test_diarization_preprocess_preserves_level_and_speaker_signal() -> None:
    audio = _tone(amplitude=0.08, dc=0.15)
    expected_rms = float(np.sqrt(np.mean((audio - np.mean(audio)) ** 2)))

    out = modal_app.prepare_audio_for_diarization(audio)

    assert out.dtype == np.float32
    assert out.shape == audio.shape
    assert np.isfinite(out).all()
    assert abs(float(np.mean(out))) < 1e-5
    np.testing.assert_allclose(float(np.sqrt(np.mean(out * out))), expected_rms, rtol=1e-5)


def test_modal_prompt_demonstrates_numeric_output_style() -> None:
    prompt = modal_app.MEETING_INITIAL_PROMPT

    assert "14/8/2026" in prompt
    assert "9:30" in prompt
    assert "57,8 km" in prompt
    assert "99%" in prompt


def test_modal_rejects_only_strong_hallucination_evidence() -> None:
    bad = type(
        "Segment",
        (),
        {"no_speech_prob": 0.9, "avg_logprob": -1.0, "compression_ratio": 1.0},
    )()
    quiet_but_plausible = type(
        "Segment",
        (),
        {"no_speech_prob": 0.8, "avg_logprob": -0.4, "compression_ratio": 1.2},
    )()

    assert modal_app._segment_is_reliable(bad) is False
    assert modal_app._segment_is_reliable(quiet_but_plausible) is True


def test_modal_rejects_impossibly_fast_word_burst() -> None:
    words = [type("Word", (), {"start": 192.02, "end": 192.46})() for _ in range(21)]
    segment = type(
        "Segment",
        (),
        {
            "start": 192.02,
            "end": 192.46,
            "words": words,
            "no_speech_prob": 0.0,
            "avg_logprob": -0.57,
            "compression_ratio": 1.02,
        },
    )()

    assert modal_app._segment_is_reliable(segment) is False
