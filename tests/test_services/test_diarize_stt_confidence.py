"""Kiểm gộp confidence theo turn — `diarize_stt._assign_words_to_turns`/`_do_tin_cay_toi_thieu`.

Thuần Python, không đụng sherpa-onnx/faster-whisper thật — `TimedWord`/`DiarizationSegment`
là dataclass nhẹ, dựng tay được.
"""

from src.services.diarization import DiarizationSegment
from src.services.diarize_stt import _assign_words_to_turns, _do_tin_cay_toi_thieu
from src.services.transcription import TimedWord


def test_do_tin_cay_toi_thieu_lay_gia_tri_nho_nhat() -> None:
    words = [
        TimedWord(text="a", start=0.0, end=0.1, confidence=0.9),
        TimedWord(text="b", start=0.1, end=0.2, confidence=0.3),
        TimedWord(text="c", start=0.2, end=0.3, confidence=0.8),
    ]
    assert _do_tin_cay_toi_thieu(words) == 0.3


def test_do_tin_cay_toi_thieu_rong_thi_none() -> None:
    words = [TimedWord(text="a", start=0.0, end=0.1, confidence=None)]
    assert _do_tin_cay_toi_thieu(words) is None


def test_do_tin_cay_toi_thieu_bo_qua_none_giua_cac_gia_tri_that() -> None:
    words = [
        TimedWord(text="a", start=0.0, end=0.1, confidence=0.9),
        TimedWord(text="b", start=0.1, end=0.2, confidence=None),
        TimedWord(text="c", start=0.2, end=0.3, confidence=0.6),
    ]
    assert _do_tin_cay_toi_thieu(words) == 0.6


def test_turn_mot_tu_yeu_giua_cau_troi_chay_van_bi_bat() -> None:
    """Đúng ca thật đã đo trong eval: câu ổn (avg cao) nhưng 1 từ/số nghe nhầm.

    "hai trăm triệu" tốt hết, riêng số bị nghe nhầm confidence thấp -> min cả turn vẫn thấp.
    """
    words = [
        TimedWord(text="hai", start=0.0, end=0.2, confidence=0.95),
        TimedWord(text="trăm", start=0.2, end=0.4, confidence=0.93),
        TimedWord(text="triệu", start=0.4, end=0.6, confidence=0.20),  # từ nghe nhầm
        TimedWord(text="đồng", start=0.6, end=0.8, confidence=0.91),
    ]
    diar = [DiarizationSegment(speaker="SPEAKER_00", start=0.0, end=1.0)]

    turns = _assign_words_to_turns(words, diar, merge_gap_s=0.5)

    assert len(turns) == 1
    assert turns[0].confidence == 0.20


def test_hai_nguoi_noi_tach_thanh_hai_turn_confidence_rieng() -> None:
    # Toàn từ có dấu tiếng Việt — tránh dính heuristic `_strip_english_junk` (lọc câu toàn
    # từ ASCII trông như tiếng Anh lẫn vào, không liên quan tới điều test này đang kiểm).
    words = [
        TimedWord(text="dạ", start=0.0, end=0.3, confidence=0.9),
        TimedWord(text="vâng", start=0.3, end=0.6, confidence=0.85),
        TimedWord(text="chị", start=2.0, end=2.3, confidence=0.4),
        TimedWord(text="ơi", start=2.3, end=2.6, confidence=0.5),
    ]
    diar = [
        DiarizationSegment(speaker="SPEAKER_00", start=0.0, end=1.0),
        DiarizationSegment(speaker="SPEAKER_01", start=1.5, end=3.0),
    ]

    turns = _assign_words_to_turns(words, diar, merge_gap_s=0.5)

    assert len(turns) == 2
    assert turns[0].speaker == "SPEAKER_00"
    assert turns[0].confidence == 0.85
    assert turns[1].speaker == "SPEAKER_01"
    assert turns[1].confidence == 0.4


def test_khong_tu_nao_co_confidence_thi_turn_none() -> None:
    # Từ có dấu tiếng Việt, cùng lý do tránh `_strip_english_junk` ở test phía trên.
    words = [
        TimedWord(text="chị", start=0.0, end=0.3),
        TimedWord(text="ơi", start=0.3, end=0.6),
    ]
    diar = [DiarizationSegment(speaker="SPEAKER_00", start=0.0, end=1.0)]

    turns = _assign_words_to_turns(words, diar, merge_gap_s=0.5)

    assert len(turns) == 1
    assert turns[0].confidence is None
