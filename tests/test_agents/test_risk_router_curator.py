"""Router sản xuất: P(Need-Curator) của Risk Assessor V2.3 quyết định gọi DeepSeek.

Bất biến quan trọng nhất KHÔNG phải "router chạy", mà là: dưới ngưỡng thì DeepSeek KHÔNG
được gọi (tiết kiệm thật), và mọi đường hỏng đều KHÔNG làm mất đoạn transcript nào.
"""

from __future__ import annotations

import json

import pytest

from src.agents.formatting import Block, Segment
from src.agents.nodes import curator
from src.config import get_settings
from src.services import risk_assessor_router


def _segs() -> list[Segment]:
    return [
        Segment(id="S0", start_ms=0, end_ms=4000, text_raw="hôm nay chúng ta họp", confidence=0.9),
        Segment(id="S1", start_ms=4000, end_ms=9000, text_raw="bên mình đang phai tiu mô đen", confidence=0.2),
    ]


def _blocks(segs: list[Segment]) -> list[Block]:
    return [Block(id="B1", header="", start_ms=0, end_ms=9000, segments=segs)]


@pytest.fixture
def nguong_dong_bang(tmp_path, monkeypatch):
    """Ngưỡng LUÔN đọc từ artifact — test cũng không được hard-code 0.29 ở chỗ khác."""
    path = tmp_path / "frozen_threshold.json"
    path.write_text(json.dumps({"frozen_threshold": 0.29, "model": "v23-test"}), encoding="utf-8")
    monkeypatch.setenv("CURATOR_RISK_ROUTER_ENABLED", "true")
    monkeypatch.setenv("CURATOR_RISK_ROUTER_THRESHOLD_PATH", str(path))
    monkeypatch.setenv("CURATOR_BACKEND", "deepseek")
    monkeypatch.setenv("CURATOR_COMPARE", "false")
    get_settings.cache_clear()
    risk_assessor_router.reset_cache()
    yield path
    get_settings.cache_clear()
    risk_assessor_router.reset_cache()


@pytest.fixture
def deepseek_gia(monkeypatch):
    """Thay DeepSeek bằng hàm giả; ghi lại đúng những lô nó được gọi."""
    goi: list[list[str]] = []

    def dat(ket_qua=None):
        async def _ds(batch, attempt=1):
            goi.append([s.id for s in batch])
            if isinstance(ket_qua, Exception):
                raise ket_qua
            if callable(ket_qua):
                return ket_qua(batch)
            return ket_qua if ket_qua is not None else [(s.id, f"đã {s.text_raw}") for s in batch]

        monkeypatch.setattr(curator, "_curate_batch_deepseek", _ds)
        monkeypatch.setattr(curator, "_nhan_model", lambda b: f"model-{b}")
        return goi

    return dat


def _cham(monkeypatch, diem: dict[str, float] | Exception):
    async def _score(records):
        if isinstance(diem, Exception):
            raise diem
        return [{"id": r["id"], "need_curator_prob": diem[r["id"]]} for r in records if r["id"] in diem]

    monkeypatch.setattr(
        "src.services.modal_risk_assessor.assess_batch_modal", _score, raising=False
    )


# --------------------------------------------------------------------- định tuyến


@pytest.mark.asyncio
async def test_duoi_nguong_khong_goi_deepseek(nguong_dong_bang, deepseek_gia, monkeypatch):
    goi = deepseek_gia()
    _cham(monkeypatch, {"S0": 0.05, "S1": 0.08})
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))

    assert goi == [], "cả lô dưới 0.29 -> TUYỆT ĐỐI không tốn một lượt gọi DeepSeek"
    for s in segs:
        assert s.text_cleaned == s.text_raw, "giữ RAW"
        assert s.curator_called is False
        assert s.curator_status == "not_routed"
    assert segs[0].need_curator_probability == 0.05


@pytest.mark.asyncio
async def test_tren_nguong_goi_deepseek(nguong_dong_bang, deepseek_gia, monkeypatch):
    goi = deepseek_gia()
    _cham(monkeypatch, {"S0": 0.05, "S1": 0.73})
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))

    assert goi, "có đoạn >= 0.29 -> phải gọi DeepSeek"
    assert segs[1].curator_called is True
    assert segs[1].curator_provider == "deepseek"
    assert segs[1].text_cleaned.startswith("đã ")
    # Đoạn dưới ngưỡng vẫn nằm trong prompt làm ngữ cảnh nhưng KHÔNG được ghi đè.
    assert segs[0].text_cleaned == segs[0].text_raw
    assert segs[0].curator_called is False


@pytest.mark.asyncio
async def test_dung_nguong_dong_bang_chu_khong_phai_confidence(nguong_dong_bang, deepseek_gia, monkeypatch):
    """0.29 là P(Need-Curator), KHÔNG phải confidence PhoWhisper."""
    goi = deepseek_gia()
    # S0 confidence CAO (0.9) nhưng router thấy rủi ro cao -> vẫn phải gọi.
    _cham(monkeypatch, {"S0": 0.29, "S1": 0.28})
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))

    assert goi, ">= ngưỡng là gọi (biên đóng)"
    assert segs[0].curator_called is True
    assert segs[1].curator_called is False, "< ngưỡng là giữ RAW dù confidence thấp"


# --------------------------------------------------------------------- đường hỏng


@pytest.mark.asyncio
async def test_router_hong_giu_hanh_vi_cu(nguong_dong_bang, deepseek_gia, monkeypatch):
    """Suy luận router lỗi -> KHÔNG bịa xác suất, rơi về hành vi production hiện tại."""
    goi = deepseek_gia()
    _cham(monkeypatch, RuntimeError("modal down"))
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))

    assert goi, "router chết không được biến thành 'giữ RAW hết' một cách im lặng"
    for s in segs:
        assert s.need_curator_probability is None
        assert s.text_cleaned, "không đoạn nào được phép mất chữ"


@pytest.mark.asyncio
async def test_deepseek_hong_giu_text_raw(nguong_dong_bang, deepseek_gia, monkeypatch):
    deepseek_gia(RuntimeError("deepseek 500"))
    _cham(monkeypatch, {"S0": 0.9, "S1": 0.9})
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))

    for s in segs:
        assert s.text_cleaned == s.text_raw, "DeepSeek hỏng -> RAW nguyên vẹn"
        assert s.curator_status == "raw_fallback"


@pytest.mark.asyncio
async def test_deepseek_vi_pham_cau_truc_giu_text_raw(nguong_dong_bang, deepseek_gia, monkeypatch):
    """Trả thiếu/đảo/bịa id -> cả lô rơi về RAW, không đoạn nào biến mất."""
    deepseek_gia(lambda batch: [("S99", "đoạn bịa ra")])
    _cham(monkeypatch, {"S0": 0.9, "S1": 0.9})
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))

    assert [s.id for s in segs] == ["S0", "S1"], "không được đổi id/thứ tự"
    for s in segs:
        assert s.text_cleaned == s.text_raw
        assert s.start_ms is not None and s.end_ms is not None


@pytest.mark.asyncio
async def test_thieu_xac_suat_thi_dung_quyet_dinh_cu_cho_dung_doan(
    nguong_dong_bang, deepseek_gia, monkeypatch
):
    goi = deepseek_gia()
    _cham(monkeypatch, {"S1": 0.02})  # S0 không được chấm
    segs = _segs()
    await curator.curate_segments(segs, _blocks(segs))

    assert segs[0].curator_called is True, "thiếu xác suất -> theo hành vi cũ (được thử)"
    assert segs[1].curator_called is False, "có xác suất và dưới ngưỡng -> giữ RAW"
    assert goi


# --------------------------------------------------------------------- đầu vào router


def test_dau_vao_router_dung_hinh_dang_luc_train():
    """Chỉ text_raw + hàng xóm + confidence. Không Gold, không bản DeepSeek."""
    segs = _segs()
    segs[0].text_cleaned = "BẢN ĐÃ SẠCH KHÔNG ĐƯỢC LỌT VÀO ĐÂY"
    rows = risk_assessor_router.build_router_inputs(segs)

    assert [r["id"] for r in rows] == ["S0", "S1"]
    assert rows[0]["text_raw"] == segs[0].text_raw
    assert rows[0]["prev_raw"] is None
    assert rows[0]["next_raw"] == segs[1].text_raw
    assert rows[1]["confidence"] == 0.2
    assert set(rows[0]) == {"id", "text_raw", "prev_raw", "next_raw", "confidence"}
    assert "SẠCH" not in json.dumps(rows, ensure_ascii=False)


def test_nguong_doc_tu_artifact_dong_bang(nguong_dong_bang):
    cfg = risk_assessor_router.load_risk_router_config()
    assert cfg.enabled is True
    assert cfg.threshold == 0.29


def test_artifact_thieu_thi_tat_router(monkeypatch, tmp_path):
    monkeypatch.setenv("CURATOR_RISK_ROUTER_ENABLED", "true")
    monkeypatch.setenv("CURATOR_RISK_ROUTER_THRESHOLD_PATH", str(tmp_path / "khong-co.json"))
    get_settings.cache_clear()
    risk_assessor_router.reset_cache()
    try:
        cfg = risk_assessor_router.load_risk_router_config()
        assert cfg.enabled is False
        assert cfg.routes(0.99) is False
    finally:
        get_settings.cache_clear()
        risk_assessor_router.reset_cache()


def test_artifact_that_trong_repo_dung_029():
    """Ngưỡng production đọc từ chính artifact benchmark, không phải hằng số trong code."""
    cfg = risk_assessor_router._load("Finetune/RiskAssessor/configs/frozen_threshold.json", True)
    assert cfg.threshold == 0.29


@pytest.mark.asyncio
async def test_ban_sua_tay_khong_bi_deepseek_de_len(nguong_dong_bang, deepseek_gia, monkeypatch):
    """Người dùng sửa tay ghi vào `text_cleaned`; chạy lại tóm tắt KHÔNG được xoá nó."""
    goi = deepseek_gia()
    _cham(monkeypatch, {"S0": 0.99, "S1": 0.99})
    segs = _segs()
    segs[0].text_cleaned = "bản người dùng tự sửa"
    await curator.curate_segments(segs, _blocks(segs))

    assert segs[0].text_cleaned == "bản người dùng tự sửa"
    assert segs[0].curator_status == "preserved"
    assert segs[0].curator_called is False
    assert goi, "vẫn gọi DeepSeek cho đoạn chưa chốt — S0 chỉ nằm trong prompt làm ngữ cảnh"
    assert segs[1].curator_called is True, "đoạn chưa chốt vẫn được làm sạch bình thường"
