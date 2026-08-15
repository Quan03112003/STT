from types import SimpleNamespace

import pytest

from src.services.transcript_postprocess import (
    clean_transcript_text,
    normalize_vietnamese_numbers,
    segment_is_reliable,
)


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("năm mươi bảy phẩy tám ki lô mét", "57,8 km"),
        ("chín mươi chín phần trăm", "99%"),
        ("quốc lộ năm mươi mốt", "quốc lộ 51"),
        ("hai mươi chín nghìn năm trăm tám mươi sáu tỷ đồng", "29.586 tỷ đồng"),
        ("ngày mười bốn tháng tám năm hai nghìn không trăm hai mươi sáu", "ngày 14/8/2026"),
        ("lúc chín giờ ba mươi", "lúc 9:30"),
        (
            "hoàn thành tháng tám năm hai nghìn không trăm hai mươi sáu",
            "hoàn thành tháng 8-2026",
        ),
        ("quy mô bốn làn và mất một giờ", "quy mô 4 làn và mất 1 giờ"),
    ],
)
def test_normalize_meeting_numbers(spoken: str, expected: str) -> None:
    assert normalize_vietnamese_numbers(spoken) == expected


def test_does_not_change_ambiguous_single_number_word() -> None:
    assert normalize_vietnamese_numbers("năm nay dự án ổn định") == "năm nay dự án ổn định"


def test_clean_transcript_collapses_decoder_repetition_and_normalizes_numbers() -> None:
    text = "Kết quả chín mươi chín phần trăm. cảm ơn cảm ơn cảm ơn cảm ơn"

    assert clean_transcript_text(text) == "Kết quả 99%. cảm ơn"


@pytest.mark.parametrize(
    "segment",
    [
        SimpleNamespace(no_speech_prob=0.9, avg_logprob=-1.0, compression_ratio=1.0),
        SimpleNamespace(no_speech_prob=0.1, avg_logprob=-1.6, compression_ratio=1.0),
        SimpleNamespace(no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=3.0),
    ],
)
def test_rejects_segments_with_strong_hallucination_evidence(segment) -> None:
    assert segment_is_reliable(segment) is False


def test_keeps_quiet_but_plausible_speech_segment() -> None:
    segment = SimpleNamespace(no_speech_prob=0.8, avg_logprob=-0.4, compression_ratio=1.2)

    assert segment_is_reliable(segment) is True


def test_rejects_impossibly_fast_hallucinated_word_burst() -> None:
    words = [SimpleNamespace(start=192.02, end=192.46) for _ in range(21)]
    segment = SimpleNamespace(
        start=192.02,
        end=192.46,
        words=words,
        no_speech_prob=0.0,
        avg_logprob=-0.57,
        compression_ratio=1.02,
    )

    assert segment_is_reliable(segment) is False
