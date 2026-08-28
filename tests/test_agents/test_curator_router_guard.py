"""Bộ test BẮT BUỘC trước khi chạy Golden benchmark (task spec §28).

Mỗi test tương ứng một đường hỏng đã quan sát được của checkpoint-22 hoặc một bất biến của
router. Cả 10 phải xanh thì mới được chạy benchmark — vì benchmark chỉ đo được chất lượng
model KHI kiến trúc an toàn đã đúng; guard thủng thì con số WER không nói lên điều gì.
"""

from __future__ import annotations

import json

import pytest

from src.agents.formatting import Block, Segment
from src.agents.nodes import curator, curator_router
from src.agents.nodes.curator import _allowed_terms
from src.agents.nodes.curator_guard import check_segment, guard_batch
from src.config import get_settings

RAW = {
    "S0": "chúng tôi báo cáo quốc hội về dự án đường cao tốc bắc nam",
    "S1": "tổng mức đầu tư là một trăm nghìn tỷ đồng",
}
IDS = ["S0", "S1"]


def _segs(conf: dict[str, float | None] | None = None) -> list[Segment]:
    conf = conf or {}
    return [
        Segment(id=i, start_ms=n * 5000, end_ms=n * 5000 + 4000, text_raw=RAW[i],
                confidence=conf.get(i))
        for n, i in enumerate(IDS)
    ]


@pytest.fixture
def router_at(tmp_path, monkeypatch):
    """Đóng băng một ngưỡng T giả rồi trỏ config vào đó."""

    def _set(threshold: float | None, verdict: str = "ROUTE"):
        path = tmp_path / "confidence_threshold.json"
        path.write_text(json.dumps({
            "threshold": threshold, "verdict": verdict,
            "confidence_metric": "min(word.probability)"}), encoding="utf-8")
        monkeypatch.setenv("CURATOR_ROUTER_ENABLED", "true")
        monkeypatch.setenv("CURATOR_ROUTER_CONFIG_PATH", str(path))
        get_settings.cache_clear()
        curator_router.reset_cache()
        return curator_router.load_router_config()

    yield _set
    get_settings.cache_clear()
    curator_router.reset_cache()


@pytest.fixture
def fake_qwen(monkeypatch):
    """Thay Modal bằng hàm giả; trả về danh sách các lô Qwen THỰC SỰ được gọi."""
    calls: list[list[str]] = []

    def _set(payload_for):
        async def _modal(segments):
            calls.append([s["id"] for s in segments])
            return {"segments": payload_for(segments), "meta": {}}

        import src.services.modal_curator as mc

        monkeypatch.setattr(mc, "curate_batch_modal", _modal)
        monkeypatch.setattr(curator, "_nhan_model", lambda b: f"model-{b}")
        monkeypatch.setenv("CURATOR_BACKEND", "qwen")
        monkeypatch.setenv("CURATOR_COMPARE", "false")
        get_settings.cache_clear()
        return calls

    yield _set
    get_settings.cache_clear()


def _echo(prefix=""):
    return lambda segs: [{"id": s["id"], "text": prefix + s["text"]} for s in segs]


async def _run(segs):
    await curator.curate_segments(segs, [Block(id="B1", header="", start_ms=0,
                                               end_ms=9000, segments=segs)])
    return {s.id: s.text_cleaned for s in segs}


# ---- 1 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_1_confidence_tren_nguong_giu_raw(router_at, fake_qwen):
    """confidence >= T -> RAW, và Qwen KHÔNG được ghi đè dù nó trả lời tốt."""
    router_at(0.5)
    fake_qwen(_echo("SỬA "))
    segs = _segs({"S0": 0.9, "S1": 0.95})
    out = await _run(segs)
    assert out == RAW, "mọi đoạn đều tự tin -> giữ nguyên bản thô"


@pytest.mark.asyncio
async def test_1b_lo_toan_tu_tin_thi_khong_goi_model(router_at, fake_qwen):
    """Và không tốn một lượt GPU nào cho lô đó."""
    router_at(0.5)
    calls = fake_qwen(_echo("SỬA "))
    await _run(_segs({"S0": 0.9, "S1": 0.95}))
    assert calls == [], "không đoạn nào được định tuyến -> không gọi model"


# ---- 2 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_2_confidence_duoi_nguong_sua_an_toan_thi_nhan(router_at, fake_qwen):
    router_at(0.5)
    fake_qwen(lambda segs: [{"id": s["id"],
                             "text": "Chúng tôi báo cáo Quốc hội về dự án đường cao tốc Bắc Nam."
                             if s["id"] == "S0" else s["text"]} for s in segs])
    out = await _run(_segs({"S0": 0.1, "S1": 0.2}))
    assert out["S0"].startswith("Chúng tôi báo cáo Quốc hội")


# ---- 3 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_3_cau_truc_hong_thi_ca_lo_ve_raw(router_at, fake_qwen):
    router_at(0.5)
    fake_qwen(lambda segs: [{"id": segs[0]["id"], "text": "chỉ còn một đoạn"}])
    out = await _run(_segs({"S0": 0.1, "S1": 0.2}))
    assert out == RAW


# ---- 4 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_4_mat_id_thi_ve_raw(router_at, fake_qwen):
    router_at(0.5)
    fake_qwen(lambda segs: [{"id": "S0", "text": "ok"}, {"id": "S9", "text": "bịa"}])
    out = await _run(_segs({"S0": 0.1, "S1": 0.2}))
    assert out == RAW


# ---- 5 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_5_doi_con_so_khong_co_can_cu_thi_ve_raw(router_at, fake_qwen):
    """"một trăm nghìn tỷ" -> "200 nghìn tỷ" là bịa số: chỉ đoạn đó rơi về RAW."""
    router_at(0.5)
    fake_qwen(lambda segs: [{"id": s["id"],
                             "text": "Tổng mức đầu tư là 200 nghìn tỷ đồng."
                             if s["id"] == "S1" else s["text"]} for s in segs])
    out = await _run(_segs({"S0": 0.1, "S1": 0.2}))
    assert out["S1"] == RAW["S1"], "số bịa -> hoàn nguyên đúng đoạn đó"
    assert out["S0"] == RAW["S0"]


def test_5b_gap_so_doc_thanh_chu_van_duoc_chap_nhan():
    """Ngược lại: "một trăm nghìn tỷ" -> "100 nghìn tỷ" là sửa ĐÚNG, không được chặn."""
    v = check_segment(RAW["S1"], "Tổng mức đầu tư là 100 nghìn tỷ đồng.", _allowed_terms())
    assert v.accepted, v.reasons


# ---- 6 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_6_thieu_confidence_thi_ve_raw_khong_goi_qwen(router_at, fake_qwen):
    """`confidence=None` = KHÔNG có tín hiệu -> giữ RAW, không suy diễn thành "chắc là tệ"."""
    router_at(0.5)
    calls = fake_qwen(_echo("SỬA "))
    out = await _run(_segs({"S0": None, "S1": None}))
    assert out == RAW and calls == []


# ---- 7 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_7_qwen_timeout_thi_ve_raw(router_at, fake_qwen, monkeypatch):
    router_at(0.5)
    fake_qwen(_echo())

    async def _boom(segments):
        raise TimeoutError("Modal quá hạn")

    import src.services.modal_curator as mc

    monkeypatch.setattr(mc, "curate_batch_modal", _boom)
    out = await _run(_segs({"S0": 0.1, "S1": 0.2}))
    assert out == RAW


# ---- 8 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_8_json_hong_thi_ve_raw(router_at, fake_qwen, monkeypatch):
    router_at(0.5)
    fake_qwen(_echo())

    async def _bad(segments):
        from src.services.modal_curator import ModalCuratorError

        raise ModalCuratorError("Qwen sinh JSON hỏng: Expecting value")

    import src.services.modal_curator as mc

    monkeypatch.setattr(mc, "curate_batch_modal", _bad)
    out = await _run(_segs({"S0": 0.1, "S1": 0.2}))
    assert out == RAW


# ---- 9 ---------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_9_doan_tu_tin_trong_lo_duoc_dinh_tuyen_van_giu_raw(router_at, fake_qwen):
    """Bất biến quan trọng nhất của router.

    S1 tự tin nhưng nằm chung lô với S0 (không tự tin). Model ĐƯỢC PHÉP thấy S1 làm ngữ
    cảnh, và ở đây nó còn viết lại S1 rất "đẹp" — nhưng bản viết lại đó TUYỆT ĐỐI không
    được ghi xuống. Thiếu chốt này thì bật router lên hoá ra lại viết lại nhiều hơn trước.
    """
    router_at(0.5)
    calls = fake_qwen(_echo("SỬA "))
    out = await _run(_segs({"S0": 0.1, "S1": 0.99}))
    assert calls == [["S0", "S1"]], "cả lô vẫn được gửi đi để làm ngữ cảnh"
    assert out["S0"].startswith("SỬA "), "đoạn được định tuyến thì nhận bản sửa"
    assert out["S1"] == RAW["S1"], "đoạn tự tin giữ RAW dù model đã viết lại"


# ---- 10 --------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_10_deepseek_van_goi_doc_lap_duoc(monkeypatch):
    """Router/guard không được làm DeepSeek mất khả năng chạy độc lập."""
    goi: list[list[str]] = []

    async def _ds(batch, attempt=1):
        goi.append([s.id for s in batch])
        return [(s.id, s.text_raw.capitalize()) for s in batch]

    monkeypatch.setattr(curator, "_curate_batch_deepseek", _ds)
    monkeypatch.setattr(curator, "_nhan_model", lambda b: f"model-{b}")
    monkeypatch.setenv("CURATOR_BACKEND", "deepseek")
    monkeypatch.setenv("CURATOR_ROUTER_ENABLED", "false")
    get_settings.cache_clear()
    curator_router.reset_cache()
    out = await _run(_segs())
    assert goi == [["S0", "S1"]]
    assert out["S0"][0].isupper()
    get_settings.cache_clear()


# ---- fail-safe hướng đúng --------------------------------------------------------------
def test_thieu_manifest_thi_ve_raw_chu_khong_ve_qwen(tmp_path, monkeypatch):
    monkeypatch.setenv("CURATOR_ROUTER_ENABLED", "true")
    monkeypatch.setenv("CURATOR_ROUTER_CONFIG_PATH", str(tmp_path / "khong-ton-tai.json"))
    get_settings.cache_clear()
    curator_router.reset_cache()
    cfg = curator_router.load_router_config()
    assert cfg.enabled is False and cfg.routes(0.01) is False
    get_settings.cache_clear()
    curator_router.reset_cache()


def test_verdict_disable_thi_khong_dinh_tuyen(router_at):
    cfg = router_at(0.6, verdict="DISABLE_QWEN_ROUTING")
    assert cfg.enabled is False and cfg.routes(0.01) is False


def test_boundary_drift_bi_chan():
    """Nội dung của đoạn khác xuất hiện trong đoạn này -> loại."""
    v = check_segment(RAW["S0"], "Tổng mức đầu tư là một trăm nghìn tỷ đồng.",
                      _allowed_terms(), other_raw=RAW["S1"])
    assert not v.accepted
    assert any("drift" in r or "deletion" in r or "insertion" in r for r in v.reasons), v.reasons


def test_target_ids_khong_bao_gio_nhan_doan_ngoai_danh_sach():
    v = guard_batch(RAW, IDS, [("S0", "Đã sửa."), ("S1", "Đã sửa.")],
                    _allowed_terms(), target_ids={"S0"})
    assert v.accepted_ids <= {"S0"}
    assert [s.reasons for s in v.segments if s.segment_id == "S1"] == [("not_routed",)]


# ---- hồi quy: guard KHÔNG được chặn việc đổi số đọc thành chữ số ------------------------
# Bản guard đầu tiên dùng luật ngây thơ `numbers(sạch) - numbers(thô)` và đã loại 8 chỉnh sửa
# ĐÚNG của DeepSeek trên benchmark Government (GOLD xác nhận cả 8), tốn 0.016 WER. Mỗi ca dưới
# đây là một ca thật lấy từ lần chạy đó.
@pytest.mark.parametrize("raw,cleaned,accept", [
    ("hai phẩy năm ngày", "2,5 ngày", True),
    ("khoảng một trăm năm mươi phút", "khoảng 150 phút", True),
    ("nghị quyết sáu sáu", "Nghị quyết 66", True),
    ("nhiệm kỳ hai ngàn hăm sáu hai ngàn ba mươi", "nhiệm kỳ 2026-2030", True),
    ("quốc hội khóa mười lăm", "Quốc hội khóa XV", True),
    ("mùng sáu tháng mười một", "mùng 6/11", True),
    ("nghị quyết ba mươi tám", "Nghị quyết 38", True),
    ("tăng trưởng đạt sáu phần trăm", "Tăng trưởng đạt 6%.", True),
    # ... nhưng vẫn phải chặn số bịa ra từ chỗ không ai nói số nào.
    ("tổng mức đầu tư là một trăm nghìn tỷ đồng",
     "Tổng mức đầu tư là 200 nghìn tỷ đồng.", False),
    ("chúng tôi xin báo cáo quốc hội", "Chúng tôi xin báo cáo Quốc hội năm 2023.", False),
])
def test_gap_so_doc_thanh_chu_so(raw, cleaned, accept):
    v = check_segment(raw, cleaned, _allowed_terms())
    assert v.accepted is accept, v.reasons
