"""QueryRewriter chạy 2 backend (DeepSeek vs Qwen trên Modal) để đối chiếu.

Bất biến quan trọng nhất được canh ở đây: câu đem đi retrieval LUÔN là của
`QUERY_REWRITER_BACKEND`, kể cả khi backend đó lỗi. Nếu để nó lặng lẽ rơi sang câu của
backend kia thì mỗi lượt hỏi lại truy hồi bằng một câu khác nhau, và phép so sánh mất sạch
ý nghĩa — đúng thứ mà chế độ compare sinh ra để đo.
"""

import pytest

from src.agents.nodes import query_rewriter as qr
from src.config import get_settings

# Rewriter chỉ chạy khi CÓ lịch sử — không có thì `rewrite_query_compare` trả thẳng câu gốc,
# không gọi backend nào (xem `query_rewriter_bo_qua_khi_rong`). Mọi test dưới đây kiểm việc
# CHỌN backend, nên phải cho chúng lịch sử, nếu không chúng chỉ kiểm cái early-exit.
_LICH_SU = "user: dự án Vinavoice là gì?\nai: Nền tảng họp có AI ghi biên bản."


@pytest.fixture
def dat_cau_hinh(monkeypatch):
    """Đặt env cho Settings rồi xoá cache — `get_settings` có `lru_cache`."""

    def _dat(
        *, backend: str = "deepseek", compare: bool = False, fallback: str = "none"
    ) -> None:
        monkeypatch.setenv("QUERY_REWRITER_BACKEND", backend)
        monkeypatch.setenv("QUERY_REWRITER_COMPARE", "true" if compare else "false")
        monkeypatch.setenv("QUERY_REWRITER_FALLBACK", fallback)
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

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "câu deepseek"
    assert [v.backend for v in variants] == ["deepseek"]
    assert variants[0].used is True


@pytest.mark.asyncio
async def test_bat_compare_tra_ve_ca_hai_dung_mot_cai_duoc_dung(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="deepseek", compare=True)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal="câu qwen")

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "câu deepseek"
    assert {v.backend for v in variants} == {"deepseek", "modal"}
    assert [v.used for v in variants].count(True) == 1
    assert next(v for v in variants if v.used).backend == "deepseek"
    assert next(v for v in variants if v.backend == "modal").query == "câu qwen"


@pytest.mark.asyncio
async def test_doi_backend_chinh_sang_modal_thi_qwen_duoc_dung(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="modal", compare=True)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal="câu qwen")

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "câu qwen"
    assert next(v for v in variants if v.used).backend == "modal"


@pytest.mark.asyncio
async def test_backend_phu_chet_khong_anh_huong_cau_dung(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="deepseek", compare=True)
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal=RuntimeError("Modal sập"))

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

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

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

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

    assert await qr.rewrite_query("nó là gì?", _LICH_SU) == "câu deepseek"


# ---- Dự phòng (production: modal chính, deepseek đỡ khi modal chết) ----


@pytest.mark.asyncio
async def test_modal_chay_duoc_thi_khong_dung_toi_deepseek(monkeypatch, dat_cau_hinh):
    """Đường bình thường phải đúng MỘT lượt gọi model — dự phòng không được chạy dự phòng."""
    dat_cau_hinh(backend="modal", fallback="deepseek")
    goi_deepseek = []

    async def gia_deepseek(text: str, history: str) -> str:
        goi_deepseek.append(text)
        return "câu deepseek"

    async def gia_modal(text: str, history: str = "") -> str:
        return "câu qwen"

    monkeypatch.setattr(qr, "_rewrite_deepseek", gia_deepseek)
    monkeypatch.setattr("src.services.modal_query_rewriter.rewrite_query_modal", gia_modal)

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "câu qwen"
    assert goi_deepseek == []
    assert [v.backend for v in variants] == ["modal"]


@pytest.mark.asyncio
async def test_modal_chet_thi_deepseek_do(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="modal", fallback="deepseek")
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal=RuntimeError("Modal timeout"))

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "câu deepseek"
    assert [v.backend for v in variants] == ["modal", "deepseek"]
    assert next(v for v in variants if v.used).backend == "deepseek"
    assert variants[0].ok is False


@pytest.mark.asyncio
async def test_ca_hai_chet_thi_ve_cau_goc(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="modal", fallback="deepseek")
    _gia_lap(
        monkeypatch,
        deepseek=RuntimeError("DeepSeek 429"),
        modal=RuntimeError("Modal timeout"),
    )

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "nó là gì?"
    assert [v.used for v in variants].count(True) == 1


@pytest.mark.asyncio
async def test_fallback_none_thi_khong_do(monkeypatch, dat_cau_hinh):
    dat_cau_hinh(backend="modal", fallback="none")
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal=RuntimeError("Modal timeout"))

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "nó là gì?"
    assert [v.backend for v in variants] == ["modal"]


@pytest.mark.asyncio
async def test_che_do_compare_khong_dung_du_phong(monkeypatch, dat_cau_hinh):
    """Compare là phép đo: backend chính chết thì về câu gốc, KHÔNG mượn câu backend kia.

    Nếu chỗ này rơi sang dự phòng thì mỗi lượt hỏi lại truy hồi bằng câu của một model khác
    nhau, và bảng đối chiếu không còn đo được gì.
    """
    dat_cau_hinh(backend="modal", compare=True, fallback="deepseek")
    _gia_lap(monkeypatch, deepseek="câu deepseek", modal=RuntimeError("Modal timeout"))

    dung, variants = await qr.rewrite_query_compare("nó là gì?", _LICH_SU)

    assert dung == "nó là gì?"
    assert next(v for v in variants if v.used).backend == "modal"


@pytest.mark.asyncio
async def test_khong_co_lich_su_thi_khong_goi_backend_nao(monkeypatch):
    """Lịch sử rỗng = không có đại từ nào để giải, nên trả thẳng câu gốc, KHÔNG gọi model.

    Đây là chỗ tiết kiệm lớn nhất trên đường chat: đo production 2026-08-27, lượt gọi này tốn
    0,67-1,01 s (DeepSeek) hoặc 1,31-1,75 s (Qwen trên Modal) trên tổng ~2,9 s một câu — mà
    5/6 câu tiếng Việt có dấu được trả về y nguyên, tức gần như luôn là một lượt gọi vô ích.

    Backend giả ở đây đếm số lần bị gọi: gọi một lần là test đỏ.
    """
    goi = {"so_lan": 0}

    async def khong_duoc_goi(text, history):
        goi["so_lan"] += 1
        return "KHONG DUOC GOI"

    monkeypatch.setattr(qr, "_rewrite_deepseek", khong_duoc_goi)

    dung, variants = await qr.rewrite_query_compare("Ngân sách quý này bao nhiêu?", "")

    assert dung == "Ngân sách quý này bao nhiêu?"
    assert goi["so_lan"] == 0, "đã gọi backend dù không có lịch sử"
    assert len(variants) == 1
    assert variants[0].used is True
    assert variants[0].latency_ms == 0
