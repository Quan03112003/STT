"""Curator hai backend: DeepSeek quyền uy, Qwen chỉ để đối chiếu.

Bất biến quan trọng nhất ở đây KHÔNG phải "Qwen chạy được", mà là "Qwen không bao giờ
lọt xuống pipeline khi CURATOR_BACKEND=deepseek" — kể cả lúc Qwen chạy tốt còn DeepSeek chết.
"""

from __future__ import annotations

import pytest

from src.agents.formatting import Block, Segment
from src.agents.nodes import curator
from src.config import get_settings


def _segs() -> list[Segment]:
    return [
        Segment(id="S0", start_ms=0, end_ms=4000, text_raw="hôm nay mình họp về phô uýt pơ"),
        Segment(id="S1", start_ms=4000, end_ms=9000, text_raw="bên mình đang phai tiu mô đen"),
    ]


def _blocks(segs: list[Segment]) -> list[Block]:
    return [Block(id="B1", header="", start_ms=0, end_ms=9000, segments=segs)]


@pytest.fixture
def che_do(monkeypatch):
    """Đặt backend/compare rồi xoá cache settings — `get_settings` có `lru_cache`."""

    def _set(backend: str = "deepseek", compare: bool = False):
        monkeypatch.setenv("CURATOR_BACKEND", backend)
        monkeypatch.setenv("CURATOR_COMPARE", "true" if compare else "false")
        get_settings.cache_clear()
        return get_settings()

    yield _set
    get_settings.cache_clear()


@pytest.fixture
def gia_lap(monkeypatch):
    """Thay hai provider bằng hàm giả, ghi lại đầu vào từng bên nhận được."""
    goi: dict[str, list] = {"deepseek": [], "qwen": []}

    # Dấu hiệu phân biệt phải là từ KHÔNG đọc được thành số: "MỘT" bị `vi_numerals.canon`
    # gấp thành chữ số 1, và guard sẽ (đúng) loại nó như một con số bịa ra.
    def dat(*, deepseek=None, qwen=None):
        async def _ds(batch, attempt=1):
            goi["deepseek"].append([s.id for s in batch])
            if isinstance(deepseek, Exception):
                raise deepseek
            return deepseek if deepseek is not None else [(s.id, f"đã {s.text_raw}") for s in batch]

        async def _qw(batch):
            goi["qwen"].append([s.id for s in batch])
            if isinstance(qwen, Exception):
                raise qwen
            return (qwen if qwen is not None else [(s.id, f"HAI {s.text_raw}") for s in batch]), {}

        monkeypatch.setattr(curator, "_curate_batch_deepseek", _ds)
        monkeypatch.setattr(curator, "_curate_batch_qwen", _qw)
        monkeypatch.setattr(curator, "_nhan_model", lambda b: f"model-{b}")
        return goi

    return dat


@pytest.mark.asyncio
async def test_che_do_deepseek_khong_goi_qwen(che_do, gia_lap):
    che_do(backend="deepseek", compare=False)
    goi = gia_lap()
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))
    assert goi["deepseek"], "DeepSeek phải chạy"
    assert goi["qwen"] == [], "tắt compare thì TUYỆT ĐỐI không gọi Qwen (tốn GPU)"
    assert segs[0].text_cleaned.startswith("đã ")


@pytest.mark.asyncio
async def test_compare_hai_backend_nhan_cung_dau_vao(che_do, gia_lap):
    che_do(backend="deepseek", compare=True)
    goi = gia_lap()
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))
    assert goi["deepseek"] == goi["qwen"], "hai backend phải nhận đúng cùng lô, cùng thứ tự"


@pytest.mark.asyncio
async def test_compare_van_chon_deepseek(che_do, gia_lap):
    che_do(backend="deepseek", compare=True)
    gia_lap()
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))
    for s in segs:
        assert s.text_cleaned.startswith("đã "), "bản ghi xuống pipeline phải là DeepSeek"


@pytest.mark.asyncio
async def test_qwen_hong_khong_lam_hong_deepseek(che_do, gia_lap):
    che_do(backend="deepseek", compare=True)
    gia_lap(qwen=RuntimeError("Modal chết"))
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))
    for s in segs:
        assert s.text_cleaned.startswith("đã ")


@pytest.mark.asyncio
async def test_deepseek_hong_KHONG_am_tham_dung_qwen(che_do, gia_lap):
    """Bất biến sống còn: DeepSeek chết thì rơi về text_raw, KHÔNG lấy Qwen thay."""
    che_do(backend="deepseek", compare=True)
    gia_lap(deepseek=RuntimeError("DeepSeek chết"))
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))
    for s in segs:
        assert s.text_cleaned == s.text_raw
        assert not s.text_cleaned.startswith("HAI ")


@pytest.mark.asyncio
async def test_qwen_bia_id_la_bi_loai(che_do, gia_lap, monkeypatch):
    """Qwen bịa id -> CẢ LÔ rơi về text_raw.

    ĐỔI HÀNH VI CÓ CHỦ Ý (trước kia chỉ bỏ riêng id lạ và vẫn nhận S0). Bịa một id nghĩa là
    ánh xạ 1-1 đã hỏng: không có gì bảo đảm nội dung "ok" thuộc về S0 chứ không phải phần
    S1 bị đẩy nhầm sang. Nhận một nửa đầu ra của một lô đã hỏng cấu trúc là đúng cách để
    nội dung trôi giữa các đoạn mà không ai thấy — xem `curator_guard.check_structure`.
    """
    che_do(backend="qwen", compare=False)

    async def _fake_modal(payload):
        return {"segments": [{"id": "S999", "text": "bịa"}, {"id": "S0", "text": "ok"}], "meta": {}}

    import src.services.modal_curator as mc

    monkeypatch.setattr(mc, "curate_batch_modal", _fake_modal)
    monkeypatch.setattr(curator, "_nhan_model", lambda b: f"model-{b}")
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))
    assert segs[0].text_cleaned == segs[0].text_raw, "cấu trúc hỏng -> cả lô giữ bản thô"
    assert segs[1].text_cleaned == segs[1].text_raw


@pytest.mark.asyncio
async def test_downstream_chi_chay_mot_lan(che_do, gia_lap, monkeypatch):
    """Compare nhân đôi Curator, KHÔNG nhân đôi các node sau."""
    che_do(backend="deepseek", compare=True)
    gia_lap()
    from src.agents import meeting_graph

    dem = {"analyst": 0}

    async def _analyze(segments, blocks):
        dem["analyst"] += 1
        return object(), []

    monkeypatch.setattr(meeting_graph, "analyze", _analyze)
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))
    state = {"transcript": type("T", (), {"segments": segs, "blocks": _blocks(segs)})()}
    await meeting_graph.analyst_node(state)
    assert dem["analyst"] == 1


def test_log_doi_chieu_khong_ro_bi_mat(che_do, gia_lap, capsys, monkeypatch):
    """Bảng đối chiếu không được in key/token — nó đi thẳng ra terminal và log server."""
    import asyncio

    che_do(backend="deepseek", compare=True)
    gia_lap()
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-super-secret-value-123")
    segs = _segs()
    asyncio.run(curator.curate_segments(segs, _blocks(segs)))
    out = capsys.readouterr().out
    assert "[CURATOR SELECTED BACKEND]" in out
    assert "deepseek" in out
    assert "sk-super-secret-value-123" not in out
    for cam in ("api_key", "token_secret", "Authorization", "Bearer"):
        assert cam not in out
