from types import SimpleNamespace

import numpy as np
import pytest

from src.services import punctuation, transcription


def _tone(*, amplitude: float = 0.02, dc: float = 0.0, seconds: float = 1.0) -> np.ndarray:
    t = np.arange(int(transcription.SAMPLE_RATE * seconds), dtype=np.float32)
    return (dc + amplitude * np.sin(2 * np.pi * 440.0 * t / transcription.SAMPLE_RATE)).astype(
        np.float32
    )


def test_prepare_audio_removes_dc_and_respects_peak_ceiling() -> None:
    audio = _tone(amplitude=0.02, dc=0.25)

    out = transcription.prepare_audio_for_stt(audio)

    assert out.dtype == np.float32
    assert out.shape == audio.shape
    assert abs(float(np.mean(out))) < 1e-5
    ceiling = 10.0 ** (transcription.PEAK_CEILING_DB / 20.0)
    assert float(np.max(np.abs(out))) <= ceiling + 1e-6
    assert float(np.sqrt(np.mean(out * out))) > 0.02


def test_prepare_audio_sanitizes_non_finite_values() -> None:
    audio = _tone()
    audio[0] = np.nan
    audio[1] = np.inf
    audio[2] = -np.inf

    out = transcription.prepare_audio_for_stt(audio)

    assert np.isfinite(out).all()


def test_clean_audio_skips_noise_reduction_for_clean_signal(monkeypatch) -> None:
    # noisereduce (va torch ben trong no) chi duoc import lazy trong clean_audio()
    # khi thuc su can khu on (xem transcription.py) - nhanh "clean" ben duoi return
    # som TRUOC khi import, nen khong con `transcription.nr` de patch nua; patch
    # thang module noisereduce that de bat neu code lo goi toi no.
    def should_not_run(**_kwargs):
        pytest.fail("noise reduction must not run for clean audio")

    monkeypatch.setattr("noisereduce.reduce_noise", should_not_run)
    monkeypatch.setattr(transcription, "estimate_noise_floor_db", lambda _audio: -60.0)
    monkeypatch.setattr(transcription, "detect_background_music", lambda _audio: False)

    out, denoised = transcription.clean_audio(_tone())

    assert denoised is False
    assert np.isfinite(out).all()


def test_music_uses_one_conservative_noise_reduction_pass(monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(transcription, "estimate_noise_floor_db", lambda _audio: -60.0)
    monkeypatch.setattr(transcription, "detect_background_music", lambda _audio: True)

    def fake_reduce_noise(**kwargs):
        calls.append(kwargs)
        return kwargs["y"]

    # Patch thang module noisereduce that: `nr` gio la bien local trong
    # clean_audio() (import lazy), khong con la thuoc tinh module de patch qua
    # `transcription.nr` nua — nhung `import noisereduce as nr` van tro toi cung
    # 1 object module trong sys.modules nen patch o day co tac dung.
    monkeypatch.setattr("noisereduce.reduce_noise", fake_reduce_noise)

    _out, denoised = transcription.clean_audio(_tone())

    assert denoised is True
    assert len(calls) == 1
    assert calls[0]["stationary"] is True
    assert calls[0]["prop_decrease"] == pytest.approx(0.65)


def test_transcribe_pcm_words_prepares_audio_without_changing_duration(monkeypatch) -> None:
    captured: dict[str, object] = {}
    settings = SimpleNamespace(
        whisper_language="vi",
        whisper_beam_size=5,
        whisper_denoise="off",
    )
    monkeypatch.setattr(transcription, "get_settings", lambda: settings)
    monkeypatch.setattr(transcription, "get_whisper_model", lambda: object())

    def fake_transcribe(_model, audio, **_kwargs):
        captured["audio"] = audio
        captured["kwargs"] = _kwargs
        return [], SimpleNamespace(language="vi")

    monkeypatch.setattr(transcription, "_transcribe_or_cpu_fallback", fake_transcribe)
    audio = _tone(amplitude=0.01, dc=0.2, seconds=2.0)

    words, text, duration = transcription.transcribe_pcm_words(
        audio,
        use_glossary_prompt=False,
        hotwords=" Bến Lức, VEC; J3-1\nVEC ",
    )

    assert words == []
    assert text == ""
    assert duration == pytest.approx(2.0)
    assert captured["audio"].shape == audio.shape
    assert abs(float(np.mean(captured["audio"]))) < 1e-5
    kwargs = captured["kwargs"]
    assert kwargs["vad_parameters"] == transcription.MEETING_VAD_PARAMETERS
    assert kwargs["initial_prompt"].startswith("Biên bản cuộc họp tiếng Việt")
    assert kwargs["hotwords"] == "Bến Lức, VEC, J3-1"


def test_hotwords_are_bounded_and_deduplicated() -> None:
    value = ",".join(["VEC", " vec ", *[f"Mã-{i}" for i in range(40)]])

    result = transcription.sanitize_hotwords(value)

    assert result is not None
    terms = result.split(", ")
    assert terms.count("VEC") == 1
    assert len(terms) == transcription.MAX_GLOSSARY_TERMS
    assert len(result) <= transcription.MAX_GLOSSARY_CHARS


def test_audio_context_probe_uses_beam_one_and_transcript_not_filename(monkeypatch) -> None:
    calls: list[dict] = []
    captured: dict[str, object] = {}

    def fake_transcribe(_model, audio, **kwargs):
        calls.append({"samples": len(audio), **kwargs})
        segment = SimpleNamespace(text="Bàn tiến độ giải ngân vốn đầu tư công")
        return [segment], SimpleNamespace(language="vi")

    def fake_resolve(**kwargs):
        captured.update(kwargs)
        return "đầu tư công"

    monkeypatch.setattr(transcription, "_transcribe_or_cpu_fallback", fake_transcribe)
    import src.services.meeting_lexicon as meeting_lexicon

    monkeypatch.setattr(meeting_lexicon, "resolve_meeting_hotwords", fake_resolve)
    audio = np.zeros(int(transcription.SAMPLE_RATE * 60), dtype=np.float32)

    result = transcription._infer_audio_hotwords(
        object(), audio, language="vi", existing=None
    )

    assert result == "đầu tư công"
    assert calls[0]["beam_size"] == 1
    assert calls[0]["word_timestamps"] is False
    assert calls[0]["samples"] == int(
        transcription.SAMPLE_RATE * transcription.AUTO_CONTEXT_SECONDS
    )
    assert captured == {
        "context_text": "Bàn tiến độ giải ngân vốn đầu tư công",
        "explicit": None,
    }


def test_meeting_prompt_uses_bounded_deduplicated_domain_terms(monkeypatch) -> None:
    monkeypatch.setattr(
        punctuation,
        "load_glossary",
        lambda: ["PhoWhisper", "  bệnh án điện tử  ", "phowhisper", "ISO 9001"],
    )

    prompt = transcription._build_initial_prompt()
    hotwords = transcription._build_hotwords()

    assert "ghi nguyên văn" in prompt
    assert "tiếng Anh" in prompt
    assert "REST API" in prompt
    assert "14/8/2026" in prompt
    assert "57,8 km" in prompt
    assert "99%" in prompt
    assert "bệnh án điện tử" in prompt
    assert prompt.count("PhoWhisper") == 1
    assert hotwords == "PhoWhisper, bệnh án điện tử, ISO 9001"


def test_live_transcribe_uses_meeting_vad_and_normalized_pcm(monkeypatch) -> None:
    captured: dict[str, object] = {}
    settings = SimpleNamespace(whisper_language="vi", whisper_beam_size=5)
    monkeypatch.setattr(transcription, "get_settings", lambda: settings)
    monkeypatch.setattr(transcription, "get_whisper_model", lambda: object())
    monkeypatch.setattr(punctuation, "load_glossary", lambda: [])

    def fake_transcribe(_model, audio, **kwargs):
        captured["audio"] = audio
        captured["kwargs"] = kwargs
        return [], SimpleNamespace(language="vi")

    monkeypatch.setattr(transcription, "_transcribe_or_cpu_fallback", fake_transcribe)
    audio = _tone(amplitude=0.01, dc=0.2, seconds=1.0)

    result = transcription.transcribe_array(audio)

    assert result.duration == pytest.approx(1.0)
    assert abs(float(np.mean(captured["audio"]))) < 1e-5
    kwargs = captured["kwargs"]
    assert kwargs["vad_parameters"] == transcription.MEETING_VAD_PARAMETERS
    assert kwargs["initial_prompt"] == transcription.MEETING_INITIAL_PROMPT
    assert kwargs["hotwords"] is None
