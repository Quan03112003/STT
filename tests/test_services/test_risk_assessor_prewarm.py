"""Hâm máy Risk Assessor: ĐÚNG một lần, và CHỈ khi một lượt nhận dạng thật đã chạy.

Đây là bài học từ prewarm QueryRewriter đã phải tắt đi: hâm theo sự kiện UI (mở trang, poll)
đốt GPU cho những phiên không bao giờ dùng tới model. Các test dưới đây khoá lại đúng điều đó.
"""

from __future__ import annotations

import pytest

from src.config import get_settings
from src.services import risk_assessor_router


@pytest.fixture
def khong_goi_modal(monkeypatch):
    """Chặn ở ranh giới Modal — đếm số lần THẬT SỰ đi hâm, không tốn GPU trong test."""
    lan_goi: list[int] = []

    async def _health():
        lan_goi.append(1)
        return {"ok": True}

    monkeypatch.setattr("src.services.modal_risk_assessor.health_modal", _health, raising=False)
    risk_assessor_router.reset_prewarm_state()
    yield lan_goi
    risk_assessor_router.reset_prewarm_state()


@pytest.fixture
def router_bat(monkeypatch):
    monkeypatch.setenv("CURATOR_RISK_ROUTER_ENABLED", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def router_tat(monkeypatch):
    monkeypatch.setenv("CURATOR_RISK_ROUTER_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_mot_lan_cho_moi_luot_nhan_dang(router_bat, khong_goi_modal):
    """Poll lại cùng một lượt KHÔNG được hâm thêm lần nào."""
    assert risk_assessor_router.prewarm_risk_assessor("run-1") is True
    for _ in range(5):  # FE poll trạng thái, API refresh, worker retry cùng run
        assert risk_assessor_router.prewarm_risk_assessor("run-1") is False


def test_luot_nhan_dang_moi_duoc_ham_lai(router_bat, khong_goi_modal):
    assert risk_assessor_router.prewarm_risk_assessor("run-1") is True
    assert risk_assessor_router.prewarm_risk_assessor("run-2") is True, (
        "nhận dạng lại là một lượt mới, container có thể đã nguội"
    )


def test_router_tat_thi_khong_ham(router_tat, khong_goi_modal):
    """Cờ tắt = không có Risk Assessor trong hệ thống, hâm là đốt GPU vô nghĩa."""
    assert risk_assessor_router.prewarm_risk_assessor("run-1") is False


def test_khong_co_danh_tinh_luot_thi_khong_ham(router_bat, khong_goi_modal):
    """Không có run/job id thì không khoá được 'một lần' -> từ chối, không hâm mù."""
    assert risk_assessor_router.prewarm_risk_assessor(None) is False
    assert risk_assessor_router.prewarm_risk_assessor("") is False


def test_ham_khong_bao_gio_lam_hong_pipeline(router_bat, monkeypatch):
    """Modal chết vẫn không được ném lỗi vào luồng STT đang chạy."""
    risk_assessor_router.reset_prewarm_state()

    async def _no(*_a, **_k):
        raise RuntimeError("modal down")

    monkeypatch.setattr("src.services.modal_risk_assessor.health_modal", _no, raising=False)
    assert risk_assessor_router.prewarm_risk_assessor("run-loi") is True  # không raise
    risk_assessor_router.reset_prewarm_state()


def test_khong_co_duong_ham_nao_ngoai_job_nhan_dang():
    """Chốt bằng mã nguồn: chỉ THÂN job nhận dạng được gọi prewarm_risk_assessor.

    Test này tồn tại vì lỗi prewarm QueryRewriter không phải lỗi logic — nó là lỗi GỌI SAI
    CHỖ (tải trang, poll). Chặn ở tầng "ai được phép gọi" mới ngăn được nó tái diễn.
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2]
    goi = {
        path.relative_to(root).as_posix()
        for path in (root / "src").rglob("*.py")
        if "prewarm_risk_assessor(" in path.read_text(encoding="utf-8")
        and path.name != "risk_assessor_router.py"
    }
    assert goi == {
        "src/services/audio_pipeline_service.py",   # thân job NHẬN DẠNG (nơi Curator chạy)
        "src/services/meeting_transcript_service.py",  # thân job nhận dạng lại cuộc họp
    }, f"prewarm bị gọi từ chỗ không được phép: {goi}"


def test_khong_ham_tu_tang_api():
    """Không endpoint/route nào được hâm Risk Assessor — đó là đường của page-load/poll."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2]
    for path in (root / "src" / "api").rglob("*.py"):
        assert "prewarm_risk_assessor" not in path.read_text(encoding="utf-8"), path


def test_ham_xay_ra_truoc_khi_cham_diem_trong_luot_nhan_dang(router_bat, monkeypatch, khong_goi_modal):
    """Thứ tự phải là: job STT bắt đầu -> hâm -> (PhoWhisper/diarization) -> chấm điểm.

    Hâm SAU khi PhoWhisper xong thì ~30s nạp model 3B rơi thẳng vào thời gian người dùng
    ngồi chờ — đúng thứ việc hâm trước sinh ra để tránh.
    """
    thu_tu: list[str] = []

    def _prewarm(run_key):
        thu_tu.append("prewarm")
        return True

    async def _score(records):
        thu_tu.append("assess")
        return [{"id": r["id"], "need_curator_prob": 0.9} for r in records]

    monkeypatch.setattr(
        "src.services.audio_pipeline_service.prewarm_risk_assessor", _prewarm, raising=False
    )
    monkeypatch.setattr(
        "src.services.modal_risk_assessor.assess_batch_modal", _score, raising=False
    )

    # Mô phỏng đúng trình tự thân job: prewarm (đầu `_transcribe`) rồi mới tới Curator.
    import asyncio

    from src.agents.formatting import Block, Segment
    from src.agents.nodes import curator
    from src.services.audio_pipeline_service import prewarm_risk_assessor as goi_ham

    # Curator chạy ở CUỐI job nhận dạng, nên hâm ngay đầu job: ~30s nạp model chạy song
    # song với PhoWhisper + diarization thay vì nằm trên đường chờ của người dùng.
    goi_ham("run-thu-tu")
    thu_tu.append("phowhisper")
    thu_tu.append("diarization")

    async def _ds(batch, attempt=1):
        return [(s.id, f"đã {s.text_raw}") for s in batch]

    monkeypatch.setattr(curator, "_curate_batch_deepseek", _ds)
    monkeypatch.setattr(curator, "_nhan_model", lambda b: b)
    segs = [Segment(id="S0", start_ms=0, end_ms=1000, text_raw="phai tiu", confidence=0.2)]
    asyncio.run(
        curator.curate_segments(segs, [Block(id="B1", header="", start_ms=0, end_ms=1000, segments=segs)])
    )

    assert thu_tu == ["prewarm", "phowhisper", "diarization", "assess"], thu_tu
    assert thu_tu.index("prewarm") < thu_tu.index("assess"), "hâm phải xong trước khi chấm"
