from src.services.live_transcript_stability import (
    evaluate_partial_stability,
    is_suspicious_repetition,
)


def test_first_partial_requires_context_and_consecutive_hypothesis():
    decision = evaluate_partial_stability(
        "",
        ". họ. họ. họ. họ.",
        speech_context_seconds=1.0,
    )
    assert decision.visible is False
    assert decision.reason == "insufficient_speech_context"


def test_compatible_growth_becomes_visible():
    decision = evaluate_partial_stability(
        "Hôm nay chúng ta",
        "Hôm nay chúng ta nói đến một số vấn đề",
        speech_context_seconds=2.0,
    )
    assert decision.visible is True
    assert decision.reason == "compatible_hypotheses"


def test_incompatible_hypotheses_remain_hidden():
    decision = evaluate_partial_stability(
        "họ họ họ họ",
        "gì thì vâng tôi",
        speech_context_seconds=2.0,
    )
    assert decision.visible is False
    assert decision.reason == "hypothesis_changed"


def test_repetition_filter_is_conservative_for_alo_alo():
    assert is_suspicious_repetition("họ họ họ họ họ") is True
    assert is_suspicious_repetition(". . . .") is True
    assert is_suspicious_repetition("Alo alo") is False

    decision = evaluate_partial_stability(
        "Alo alo",
        "Alo alo mọi người có nghe rõ không",
        speech_context_seconds=2.0,
    )
    assert decision.visible is True


def test_five_second_first_hypothesis_needs_strong_acoustic_evidence():
    strong = evaluate_partial_stability(
        "",
        "Hôm nay chúng ta kiểm tra hệ thống streaming",
        speech_context_seconds=5.0,
        speech_ratio=0.8,
    )
    weak_known_phrase = evaluate_partial_stability(
        "",
        "Cảm ơn các bạn đã theo dõi",
        speech_context_seconds=5.0,
        speech_ratio=0.4,
    )

    assert strong.visible is False
    assert strong.reason == "needs_consecutive_hypothesis"
    opted_out = evaluate_partial_stability(
        "",
        "Hôm nay chúng ta kiểm tra hệ thống streaming",
        speech_context_seconds=5.0,
        speech_ratio=0.8,
        require_consecutive=False,
    )
    assert opted_out.visible is True
    assert weak_known_phrase.visible is False
    assert weak_known_phrase.reason == "known_phrase_with_weak_acoustics"
