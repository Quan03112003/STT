"""Hâm nóng trước container QueryRewriter.

Bất biến: hâm nóng là TỐI ƯU ĐỘ TRỄ, không phải tính năng. Nó không được chặn chỗ gọi,
không được ném lỗi ra ngoài, và không được biến việc mở/đóng khung chat thành nhiều lần
thuê GPU.
"""

from __future__ import annotations

import pytest

from src.config import get_settings
from src.services import modal_query_rewriter as mqr


@pytest.fixture(autouse=True)
def _sach(monkeypatch):
    mqr.reset_prewarm_throttle()
    yield
    mqr.reset_prewarm_throttle()
    get_settings.cache_clear()


def _bat_modal(monkeypatch, backend="modal", compare=False):
    monkeypatch.setenv("QUERY_REWRITER_BACKEND", backend)
    monkeypatch.setenv("QUERY_REWRITER_COMPARE", "true" if compare else "false")
    get_settings.cache_clear()


def _gia_lap_lop(monkeypatch) -> list[str]:
    goi: list[str] = []

    class _Method:
        def spawn(self):
            goi.append("spawn")

    class _Instance:
        health = _Method()

    monkeypatch.setattr(mqr, "_lay_lop_rewriter", lambda: (lambda: _Instance()))
    return goi


def test_ham_nong_khi_backend_la_modal(monkeypatch):
    _bat_modal(monkeypatch)
    goi = _gia_lap_lop(monkeypatch)
    mqr.prewarm_modal("test")
    for t in __import__("threading").enumerate():
        if t.name == "prewarm-query-rewriter":
            t.join(timeout=5)
    assert goi == ["spawn"]


def test_khong_ham_khi_backend_deepseek(monkeypatch):
    """DeepSeek không dùng Modal — hâm nóng là thuê GPU vô ích, tốn tiền thật."""
    _bat_modal(monkeypatch, backend="deepseek", compare=False)
    goi = _gia_lap_lop(monkeypatch)
    mqr.prewarm_modal("test")
    assert goi == []


def test_van_ham_khi_bat_compare(monkeypatch):
    """Compare chạy cả hai backend, nên Modal vẫn nằm trên đường chạy."""
    _bat_modal(monkeypatch, backend="deepseek", compare=True)
    goi = _gia_lap_lop(monkeypatch)
    mqr.prewarm_modal("test")
    for t in __import__("threading").enumerate():
        if t.name == "prewarm-query-rewriter":
            t.join(timeout=5)
    assert goi == ["spawn"]


def test_chan_goi_don(monkeypatch):
    """Mở/đóng khung chat 5 lần liên tiếp chỉ được thuê GPU MỘT lần."""
    _bat_modal(monkeypatch)
    goi = _gia_lap_lop(monkeypatch)
    for _ in range(5):
        mqr.prewarm_modal("test")
    for t in __import__("threading").enumerate():
        if t.name == "prewarm-query-rewriter":
            t.join(timeout=5)
    assert goi == ["spawn"]


def test_ham_hong_khong_nem_loi(monkeypatch):
    """Modal chết thì chat vẫn phải chạy — hâm nóng không được làm sập chỗ gọi."""
    _bat_modal(monkeypatch)

    def _no(*_a, **_k):
        raise RuntimeError("Modal sập")

    monkeypatch.setattr(mqr, "_lay_lop_rewriter", _no)
    mqr.prewarm_modal("test")  # không được raise
    for t in __import__("threading").enumerate():
        if t.name == "prewarm-query-rewriter":
            t.join(timeout=5)


def test_khong_chan_cho_goi(monkeypatch):
    """Phần đi mạng phải nằm ở thread nền: chỗ gọi trả về gần như tức thì."""
    import time

    _bat_modal(monkeypatch)

    class _Method:
        def spawn(self):
            time.sleep(2.0)

    class _Instance:
        health = _Method()

    monkeypatch.setattr(mqr, "_lay_lop_rewriter", lambda: (lambda: _Instance()))
    t0 = time.perf_counter()
    mqr.prewarm_modal("test")
    assert time.perf_counter() - t0 < 0.5, "prewarm_modal đang chặn chỗ gọi"
