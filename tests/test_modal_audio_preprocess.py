import numpy as np
import pytest

from src.modal import modal_app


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
    # Audio sạch = nền thấp VÀ SNR cao. Phải giả lập cả hai: khử nhiễu giờ còn bật theo
    # SNR (file thu xa micro có nền thấp nhưng SNR vẫn tệ — xem SNR_THRESHOLD_DB).
    monkeypatch.setattr(modal_app, "estimate_snr_db", lambda _audio: 40.0)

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
    assert "tiếng Anh" in prompt
    assert "REST API" in prompt


def test_modal_vad_keeps_half_second_context_around_speech() -> None:
    params = modal_app.MEETING_VAD_PARAMETERS

    assert params["min_silence_duration_ms"] == 700
    assert params["speech_pad_ms"] == 500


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


def test_modal_passes_runtime_hotwords_to_phowhisper(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeModel:
        def transcribe(self, _audio, **kwargs):
            captured.update(kwargs)
            return [], object()

    worker_cls = modal_app.PhoWhisperGPU._get_user_cls()
    worker = object.__new__(worker_cls)
    worker.model_vi = FakeModel()
    worker.model_en = FakeModel()
    monkeypatch.setattr(modal_app, "prepare_audio_for_stt", lambda audio: audio)
    monkeypatch.setattr(modal_app, "_speech_windows", lambda _audio: [])

    words, duration, _elapsed, recovery, language, _regions = worker._chay_stt(
        np.zeros(modal_app.SAMPLE_RATE, dtype=np.float32),
        5,
        "Bến Lức, VEC, J3-1",
        None,
    )

    assert words == []
    assert recovery == []
    assert duration == pytest.approx(1.0)
    assert language == "vi"
    assert captured["hotwords"] == "Bến Lức, VEC, J3-1"


def test_modal_context_probe_is_bounded_and_uses_beam_one(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeModel:
        def transcribe(self, audio, **kwargs):
            captured["samples"] = len(audio)
            captured.update(kwargs)
            info = type(
                "Info", (), {"language": "vi", "language_probability": 0.98}
            )()
            return [type("Segment", (), {"text": " đầu tư công "})()], info

    worker_cls = modal_app.PhoWhisperGPU._get_user_cls()
    worker = object.__new__(worker_cls)
    worker.model_en = FakeModel()
    monkeypatch.setattr(modal_app, "prepare_audio_for_stt", lambda audio: audio)
    audio = np.zeros(modal_app.SAMPLE_RATE * 60, dtype=np.float32)

    result = worker._probe_context(audio, "VEC")

    assert result["text"] == "đầu tư công"
    assert result["language"] == "vi"
    assert captured["samples"] == int(
        modal_app.SAMPLE_RATE * modal_app.AUTO_CONTEXT_SECONDS
    )
    assert captured["beam_size"] == 1
    assert captured["word_timestamps"] is False
    assert captured["language"] is None
    assert captured["hotwords"] is None


def test_modal_routes_english_to_multilingual_model(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    class FakeModel:
        def __init__(self, name: str):
            self.name = name

        def transcribe(self, _audio, **kwargs):
            calls.append((self.name, kwargs))
            return [], object()

    worker_cls = modal_app.PhoWhisperGPU._get_user_cls()
    worker = object.__new__(worker_cls)
    worker.model_vi = FakeModel("vi")
    worker.model_en = FakeModel("en")
    monkeypatch.setattr(modal_app, "prepare_audio_for_stt", lambda audio: audio)
    monkeypatch.setattr(modal_app, "_speech_windows", lambda _audio: [])

    _words, _duration, _elapsed, _recovery, language, _regions = worker._chay_stt(
        np.zeros(modal_app.SAMPLE_RATE, dtype=np.float32),
        5,
        "",
        None,
        language="en",
    )

    assert calls[0][0] == "en"
    assert calls[0][1]["language"] == "en"
    assert calls[0][1]["initial_prompt"] == modal_app.ENGLISH_MEETING_INITIAL_PROMPT
    assert language == "en"


def test_modal_auto_routes_language_changes_across_the_full_timeline(monkeypatch) -> None:
    detections = iter([("vi", 0.99, []), ("en", 0.98, [])])

    def word(text: str):
        return type(
            "Word", (), {"word": text, "start": 5.0, "end": 5.4, "probability": 0.95}
        )()

    def segment(text: str):
        return type(
            "Segment",
            (),
            {
                "start": 5.0,
                "end": 5.4,
                "words": [word(text)],
                "no_speech_prob": 0.0,
                "avg_logprob": -0.2,
                "compression_ratio": 1.0,
            },
        )()

    class FakeVietnameseModel:
        def transcribe(self, _audio, **_kwargs):
            return [segment("xin chào")], object()

    class FakeMultilingualModel:
        def detect_language(self, _audio, **_kwargs):
            return next(detections)

        def transcribe(self, _audio, **_kwargs):
            return [segment("hello")], object()

    worker_cls = modal_app.PhoWhisperGPU._get_user_cls()
    worker = object.__new__(worker_cls)
    worker.model_vi = FakeVietnameseModel()
    worker.model_en = FakeMultilingualModel()
    monkeypatch.setattr(modal_app, "prepare_audio_for_stt", lambda audio: audio)
    monkeypatch.setattr(modal_app, "_speech_windows", lambda _audio: [(0.0, 30.0)])
    monkeypatch.setattr(modal_app, "_find_recovery_intervals", lambda *_args: [])

    words, duration, _elapsed, _recovery, language, regions = worker._chay_stt(
        np.zeros(modal_app.SAMPLE_RATE * 30, dtype=np.float32),
        5,
        "",
        None,
        language="auto",
    )

    assert language == "mixed"
    assert [region["language"] for region in regions] == ["vi", "en"]
    assert [item["text"] for item in words] == ["xin chào", "hello"]
    assert words[0]["start"] == pytest.approx(5.0)
    assert words[1]["start"] == pytest.approx(19.2)
    assert duration == pytest.approx(30.0)


def test_modal_language_detector_failure_uses_auditable_probe_fallback(
    monkeypatch,
) -> None:
    class FailingModel:
        def detect_language(self, _audio, **_kwargs):
            raise RuntimeError("detector unavailable")

    worker_cls = modal_app.PhoWhisperGPU._get_user_cls()
    worker = object.__new__(worker_cls)
    worker.model_en = FailingModel()
    monkeypatch.setattr(modal_app, "_speech_windows", lambda _audio: [(0.0, 15.0)])

    regions = worker._detect_language_regions(
        np.zeros(modal_app.SAMPLE_RATE * 15, dtype=np.float32),
        fallback_language="vi",
    )

    assert regions[0]["language"] == "vi"
    assert "detector unavailable" in regions[0]["blocks"][0]["detection_error"]


def test_modal_diarization_turns_split_when_language_changes() -> None:
    words = [
        {"text": "xin chào", "start": 0.0, "end": 0.5, "language": "vi"},
        {"text": "hello", "start": 0.6, "end": 1.0, "language": "en"},
    ]
    diarization = [{"speaker": "SPEAKER_00", "start": 0.0, "end": 2.0}]

    turns = modal_app._assign_turns(words, diarization, merge_gap_s=0.8)

    assert [turn["language"] for turn in turns] == ["vi", "en"]
    assert [turn["text"] for turn in turns] == ["xin chào", "hello"]


def test_modal_recovers_speech_gap_without_vad_and_merges_timestamps(monkeypatch) -> None:
    calls: list[dict] = []

    def word(text: str, start: float, end: float):
        return type(
            "Word", (), {"word": text, "start": start, "end": end, "probability": 0.95}
        )()

    def segment(start: float, end: float, words, avg_logprob: float = -0.2):
        return type(
            "Segment",
            (),
            {
                "start": start,
                "end": end,
                "words": words,
                "no_speech_prob": 0.0,
                "avg_logprob": avg_logprob,
                "compression_ratio": 1.0,
            },
        )()

    class FakeModel:
        def transcribe(self, _audio, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return [
                    segment(0.0, 0.5, [word("trước", 0.1, 0.4)]),
                    segment(2.5, 3.0, [word("sau", 2.6, 2.9)]),
                ], object()
            return [
                segment(
                    0.0,
                    2.0,
                    [word("29.586", 1.0, 1.4), word("tỷ", 1.45, 1.7)],
                    avg_logprob=-1.6,
                )
            ], object()

    worker_cls = modal_app.PhoWhisperGPU._get_user_cls()
    worker = object.__new__(worker_cls)
    worker.model_vi = FakeModel()
    worker.model_en = FakeModel()
    monkeypatch.setattr(modal_app, "prepare_audio_for_stt", lambda audio: audio)
    monkeypatch.setattr(modal_app, "_speech_windows", lambda _audio: [(0.0, 3.0)])

    words, duration, _elapsed, recovery, language, _regions = worker._chay_stt(
        np.zeros(modal_app.SAMPLE_RATE * 3, dtype=np.float32),
        5,
        "VEC",
        None,
    )

    assert [item["text"] for item in words] == ["trước", "29.586", "tỷ", "sau"]
    assert [item["start"] for item in words] == sorted(item["start"] for item in words)
    assert duration == pytest.approx(3.0)
    assert language == "vi"
    assert calls[1]["vad_filter"] is False
    assert calls[1]["beam_size"] == modal_app.RECOVERY_BEAM_SIZE
    assert calls[1]["hotwords"] == "VEC"
    assert recovery[0]["replaced"] is True
    assert recovery[0]["accepted"] == "29.586 tỷ"


def test_modal_marks_implausibly_long_word_for_recovery() -> None:
    words = [
        {"text": "hơn", "start": 105.88, "end": 106.14},
        {"text": "mươi", "start": 106.52, "end": 111.72},
        {"text": "hai", "start": 111.72, "end": 112.02},
    ]

    intervals = modal_app._find_recovery_intervals(words, [], [], 192.49)

    assert intervals == [(105.02, 113.22)]


def test_merge_word_dicts_preserves_probability() -> None:
    words = modal_app._merge_word_dicts(
        [{"text": "xin", "start": 0.1, "end": 0.3, "probability": 0.91}],
        [],
    )

    assert words[0]["probability"] == pytest.approx(0.91)
