from types import SimpleNamespace

import pytest

from src.services.transcript_postprocess import (
    clean_transcript_text,
    normalize_technical_codes,
    normalize_vietnamese_numbers,
    segment_is_reliable,
)
from src.services.stt_modal import _clean_words_by_language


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


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("hơn một năm đảm nhận", "hơn một năm đảm nhận"),
        (
            "sinh năm một nghìn chín trăm sáu mươi lăm",
            "sinh năm 1965",
        ),
        (
            "đầu năm hai nghìn không trăm hai mươi hai",
            "đầu năm 2022",
        ),
        ("bệnh nhi mười năm tuổi", "bệnh nhi 15 tuổi"),
        ("ngày mười năm", "ngày 15"),
        ("mười năm công tác", "mười năm công tác"),
    ],
)
def test_preserves_temporal_nam_and_normalizes_spoken_year(
    spoken: str, expected: str
) -> None:
    assert normalize_vietnamese_numbers(spoken) == expected


def test_clean_transcript_collapses_decoder_repetition_and_normalizes_numbers() -> None:
    text = "Kết quả chín mươi chín phần trăm. cảm ơn cảm ơn cảm ơn cảm ơn"

    # "Cảm ơn" viết hoa: sau dấu chấm là câu mới (xem `viet_hoa_dau_cau`).
    assert clean_transcript_text(text) == "Kết quả 99%. Cảm ơn"


def test_clean_transcript_preserves_english_sentences() -> None:
    text = "The project team reviewed the database migration and REST API rollout."

    assert clean_transcript_text(text, language="en") == text
    assert clean_transcript_text("Owners: A. B. C. D.", language="en") == "Owners: A. B. C. D."


def test_mixed_transcript_postprocesses_each_language_span_independently() -> None:
    words = [
        {"text": "chín mươi chín phần trăm", "language": "vi"},
        {"text": "The REST API is ready.", "language": "en"},
    ]

    assert _clean_words_by_language(words, None) == "99% The REST API is ready."


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("gói thầu j ba đến một", "gói thầu J3-1"),
        ("gói thầu ba đến một", "gói thầu J3-1"),
        ("gói thầu x l gạch ngang n g năm mươi mốt", "gói thầu XL-NG51"),
        ("gói x n g 51", "gói XL-NG51"),
        ("gói xng g 51", "gói XL-NG51"),
        ("gói XNG gờ 51", "gói XL-NG51"),
        ("gói X nờ g 51", "gói XL-NG51"),
        ("cầu nhánh n một", "cầu nhánh N1"),
        ("cầu nhánh nờ một", "cầu nhánh N1"),
        ("mã a gạch dưới b hai", "mã A_B2"),
        ("ký hiệu mở ngoặc n một đóng ngoặc", "ký hiệu (N1)"),
        ("mã (( n một ))", "mã (N1)"),
    ],
)
def test_normalize_spoken_technical_codes(spoken: str, expected: str) -> None:
    assert normalize_technical_codes(spoken) == expected
    # `clean_transcript_text` viết hoa chữ đầu câu, còn `normalize_technical_codes`
    # thì không — so ở dạng chữ thường vì test này kiểm mã kỹ thuật, không kiểm hoa/thường.
    assert clean_transcript_text(spoken).lower() == expected.lower()


def test_does_not_convert_symbol_words_outside_a_code_context() -> None:
    text = "từ ba đến một người và mở ngoặc để giải thích"

    assert normalize_technical_codes(text) == text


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
