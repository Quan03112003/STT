"""QueryRewriter chạy 2 backend (DeepSeek vs Qwen trên Modal) để đối chiếu.

Bất biến quan trọng nhất được canh ở đây: câu đem đi retrieval LUÔN là của
`QUERY_REWRITER_BACKEND`, kể cả khi backend đó lỗi. Nếu để nó lặng lẽ rơi sang câu của
backend kia thì mỗi lượt hỏi lại truy hồi bằng một câu khác nhau, và phép so sánh mất sạch
ý nghĩa — đúng thứ mà chế độ compare sinh ra để đo.
"""

import pytest

from src.agents.nodes import query_rewriter as qr
from src.config import get_settings


@pytest.fixture
def dat_cau_hinh(monkeypatch):
    """Đặt env cho Settings rồi xoá cache — `get_settings` có `lru_cache`."""

    def _dat(*, backend: str = "deepseek", compare: bool = False) -> None:
        monkeypatch.setenv("QUERY_REWRITER_BACKEND", backend)
        monkeypatch.setenv("QUERY_REWRITER_COMPARE", "true" if compare else "false")
        get_settings.cache_clear()

    yield _dat
    get_settings.cache_clear()


def _gia_lap(monkeypatch, *, deepseek=None, modal=None) -> None:
    """Thay hai backend bằng hàm giả. Truyền một `Exception` để mô phỏng backend chết."""

    async def gia_deepseek(text: str, history: str) -> str:
        if isinstance(deepseek, Exception):
            raise deepseek
        return deepseek

    async def gia_modal(text: str, history: str = "") -> str:
        if isinstance(modal, Exception):
            raise modal
        return modal

    monkeypatch.setattr(qr, "_rewrite_deepseek", gia_deepseek)
    monkeypatch.setattr(
        "src.services.modal_query_rewriter.rewrite_query_modal", gia_modal
    )


@pytest.mark.asyncio
async def test_tat_compare_chi_chay_backend_chinh(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="deepseek", compare=False)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal="câu qwen")

    dung, variants = await qr.rewrite_query_compare("nó là gì?", "")

    assert dung == "câu deepseek"
    assert [v.backend for v in variants] == ["deepseek"]
    assert variants[0].used is True


@pytest.mark.asyncio
async def test_bat_compare_tra_ve_ca_hai_dung_mot_cai_duoc_dung(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="deepseek", compare=True)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal="câu qwen")

    dung, variants = await qr.rewrite_query_compare("nó là gì?", "")

    assert dung == "câu deepseek"
    assert {v.backend for v in variants} == {"deepseek", "modal"}
    assert [v.used for v in variants].count(True) == 1
    assert next(v for v in variants if v.used).backend == "deepseek"
    assert next(v for v in variants if v.backend == "modal").query == "câu qwen"


@pytest.mark.asyncio
async def test_doi_backend_chinh_sang_modal_thi_qwen_duoc_dung(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="modal", compare=True)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal="câu qwen")

    dung, variants = await qr.rewrite_query_compare("nó là gì?", "")

    assert dung == "câu qwen"
    assert next(v for v in variants if v.used).backend == "modal"


@pytest.mark.asyncio
async def test_backend_phu_chet_khong_anh_huong_cau_dung(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="deepseek", compare=True)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal=RuntimeError("Modal sập"))

    dung, variants = await qr.rewrite_query_compare("nó là gì?", "")

    assert dung == "câu deepseek"
    hong = next(v for v in variants if v.backend == "modal")
    assert hong.ok is False
    assert "Modal sập" in (hong.error or "")
    # Backend hỏng vẫn phải cho ra câu dùng được (câu gốc) để UI hiện thẳng field này.
    assert hong.query == "nó là gì?"


@pytest.mark.asyncio
async def test_backend_chinh_chet_thi_dung_cau_goc_chu_khong_muon_cua_backend_kia(
    monkeypatch, dat_cau_hinh
):
    dat_cau_hinh(backend="deepseek", compare=True)
    _gia_lap(monkeypatch, deepseek=RuntimeError("DeepSeek 429"), modal="câu qwen")

    dung, variants = await qr.rewrite_query_compare("nó là gì?", "")

    assert dung == "nó là gì?"
    assert next(v for v in variants if v.backend == "modal").query == "câu qwen"


@pytest.mark.asyncio
async def test_cau_rong_khong_goi_backend_nao(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="deepseek", compare=True)
    _gia_lap(monkeypatch, deepseek=RuntimeError("không được gọi"), modal=RuntimeError("không được gọi"))

    dung, variants = await qr.rewrite_query_compare("   ", "")

    assert dung == ""
    assert variants == []


@pytest.mark.asyncio
async def test_rewrite_query_giu_nguyen_hop_dong_cu(monkeypatch, dat_cau_hinh):
    """Call site cũ (`rag_answer`, `chat_service`) vẫn nhận đúng một chuỗi."""
    dat_cau_hinh(backend="deepseek", compare=True)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal="câu qwen")

    assert await qr.rewrite_query("nó là gì?", "") == "câu deepseek"
