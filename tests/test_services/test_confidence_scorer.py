"""Kiểm `ConfidenceScorer.can_xem_lai` — HITL #1 tính năng hợp đồng.

Thuần Python, không đụng DB/LLM/STT thật — xem docstring `confidence_scorer.py` để biết vì
sao chỉ còn một ngưỡng (`stt_confidence_threshold`) so với bản phác thảo trong plan.
"""

from src.config import Settings
from src.services.confidence_scorer import ConfidenceScorer


def _diem(nguong: float = 0.55) -> ConfidenceScorer:
    return ConfidenceScorer(Settings(stt_confidence_threshold=nguong))


def test_duoi_nguong_thi_can_xem_lai() -> None:
    assert _diem().can_xem_lai(0.30) is True


def test_tren_nguong_thi_khong_can_xem_lai() -> None:
    assert _diem().can_xem_lai(0.90) is False


def test_dung_bang_nguong_thi_khong_can_xem_lai() -> None:
    # < nguong mới bắt xem lại — == nguong coi là đủ.
    assert _diem(0.55).can_xem_lai(0.55) is False


def test_none_thi_khong_bat_xem_lai() -> None:
    # Không đo được (job cũ trước HITL #1) -> đừng suy diễn ra "chắc là tệ".
    assert _diem().can_xem_lai(None) is False


def test_nguong_khac_nhau_cho_ket_qua_khac_nhau() -> None:
    assert _diem(0.20).can_xem_lai(0.30) is False
    assert _diem(0.80).can_xem_lai(0.30) is True
