from src.services.streaming_asr_config import StreamingASRConfig
from src.services.streaming_asr_quality import ASRResult, evaluate_asr_quality

CONFIG = StreamingASRConfig()


def test_unstable_first_partial_stays_recognizing_then_compatible_text_is_visible():
    first = evaluate_asr_quality(
        ASRResult("Hôm nay chúng ta kiểm tra hệ thống"),
        previous_text="",
        speech_context_seconds=5.0,
        speech_ratio=0.9,
        is_final=False,
        config=CONFIG,
    )
    stable = evaluate_asr_quality(
        ASRResult("Hôm nay chúng ta kiểm tra hệ thống streaming"),
        previous_text="Hôm nay chúng ta kiểm tra hệ thống",
        speech_context_seconds=7.0,
        speech_ratio=0.9,
        is_final=False,
        config=CONFIG,
    )
    assert first.state == "recognizing"
    assert stable.state == "stable_partial"


def test_repetitive_garbage_is_suppressed_but_alo_alo_survives():
    garbage = evaluate_asr_quality(
        ASRResult("họ họ họ họ họ"),
        previous_text="",
        speech_context_seconds=5.0,
        speech_ratio=0.9,
        is_final=True,
        config=CONFIG,
    )
    legitimate = evaluate_asr_quality(
        ASRResult("Alo alo, mọi người nghe rõ không?"),
        previous_text="",
        speech_context_seconds=2.0,
        speech_ratio=0.9,
        is_final=True,
        config=CONFIG,
    )
    assert garbage.state == "drop"
    assert legitimate.state == "final"


def test_known_phrase_is_weak_signal_not_blacklist():
    weak = evaluate_asr_quality(
        ASRResult(
            "Xin chào và hẹn gặp lại.",
            no_speech_prob=0.92,
            avg_logprob=-1.2,
        ),
        previous_text="",
        speech_context_seconds=2.0,
        speech_ratio=0.1,
        is_final=True,
        config=CONFIG,
    )
    strong = evaluate_asr_quality(
        ASRResult(
            "Xin chào và hẹn gặp lại.",
            no_speech_prob=0.05,
            avg_logprob=-0.2,
        ),
        previous_text="",
        speech_context_seconds=2.0,
        speech_ratio=0.9,
        is_final=True,
        config=CONFIG,
    )
    assert weak.state == "drop"
    assert strong.state == "final"
