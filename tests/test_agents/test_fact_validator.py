"""Kiểm `FactValidator` — Tier 1 (định lượng, tất định) + Tier 2 (định tính, LLM-as-a-Judge).

Tier 2 KHÔNG gọi LLM thật trong test — mock `ainvoke_ket_qua`, theo đúng pattern đã dùng ở
`tests/test_agents/test_meeting_graph_facts.py` (monkeypatch một hàm `async def` tường minh).
"""

import pytest

from src.agents.formatting import Segment
from src.agents.nodes.analyst import Evidence
from src.agents.nodes.fact_extractor import (
    CommitmentAssessment,
    ExtractedFact,
    FactValidator,
    QualitativeCritic,
    QuantitativeValidator,
)


def _fact(**kwargs) -> ExtractedFact:
    base = dict(
        type="decision",
        topic="Chọn LLM",
        content="Nhóm chốt dùng DeepSeek",
        evidence=[Evidence(segment_id="S1", quote="chốt DeepSeek")],
    )
    base.update(kwargs)
    return ExtractedFact(**base)


def _seg(sid: str, text_raw: str) -> Segment:
    return Segment(id=sid, start_ms=0, end_ms=9000, text_raw=text_raw)


# --------------------------------------------------------------- Tier 1: QuantitativeValidator


def test_tier1_khong_co_due_date_thi_tra_none():
    validator = QuantitativeValidator({})
    assert validator.kiem_dinh_han("", []) is None


def test_tier1_ngay_duoc_noi_ro_thi_dat():
    seg = _seg("S1", "hoàn thành trước ngày ba mươi tháng sáu năm hai ngàn không trăm hai mươi sáu")
    validator = QuantitativeValidator({"S1": seg})
    ket_qua = validator.kiem_dinh_han("2026-06-30", [Evidence(segment_id="S1", quote="trước 30/6/2026")])
    assert ket_qua.dat is True
    assert ket_qua.confidence == 1.0
    assert ket_qua.ten_truong == "due_date"


def test_tier1_ngay_suy_dien_thi_khong_dat():
    """Ca gốc docs/architecture/18 §1.6: nguồn nói 'quý hai năm 2027', due_date bịa."""
    seg = _seg("S1", "phấn đấu trong quý hai năm hai ngàn không trăm hai mươi bảy hoàn thành")
    validator = QuantitativeValidator({"S1": seg})
    ket_qua = validator.kiem_dinh_han(
        "2027-06-30", [Evidence(segment_id="S1", quote="phấn đấu trong quý hai năm 2027")]
    )
    assert ket_qua.dat is False
    assert ket_qua.confidence == 0.5
    assert ket_qua.ly_do != ""


# --------------------------------------------------------------- Tier 2: QualitativeCritic


def test_tier2_chi_cham_decision_va_commitment():
    critic = QualitativeCritic()
    assert critic.can_cham("decision") is True
    assert critic.can_cham("commitment") is True
    assert critic.can_cham("open_question") is False
    assert critic.can_cham("risk") is False
    assert critic.can_cham("info") is False


@pytest.mark.asyncio
async def test_tier2_dong_thuan_thi_diem_1(monkeypatch):
    async def gia_lap(llm, prompt, *, ten):
        return CommitmentAssessment(score=1.0, reasoning="Hai bên đã đồng ý mức 8%")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", gia_lap)

    critic = QualitativeCritic()
    fact = _fact(type="decision", content="Chốt mức lãi 8%")
    ket_qua = await critic.cham(fact, {})

    assert ket_qua.dat is True
    assert ket_qua.confidence == 1.0


@pytest.mark.asyncio
async def test_tier2_de_xuat_mot_phia_thi_diem_0_5(monkeypatch):
    async def gia_lap(llm, prompt, *, ten):
        return CommitmentAssessment(score=0.5, reasoning="Mới là đề xuất một phía, chưa xác nhận")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", gia_lap)

    critic = QualitativeCritic()
    fact = _fact(type="commitment", content="Cố gắng hoàn thành trong quý 2")
    ket_qua = await critic.cham(fact, {})

    assert ket_qua.dat is False
    assert ket_qua.confidence == 0.5


@pytest.mark.asyncio
async def test_tier2_gia_dinh_thi_diem_0_2(monkeypatch):
    async def gia_lap(llm, prompt, *, ten):
        return CommitmentAssessment(score=0.2, reasoning="Chỉ là ví dụ minh hoạ, không phải điều khoản thật")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", gia_lap)

    critic = QualitativeCritic()
    fact = _fact(type="decision", content="Nếu phạt 10% thì cao quá")
    ket_qua = await critic.cham(fact, {})

    assert ket_qua.dat is False
    assert ket_qua.confidence == 0.2


@pytest.mark.asyncio
async def test_tier2_loi_ky_thuat_khong_bien_thanh_phan_quyet_xau(monkeypatch):
    """Cùng nguyên tắc Critic đã áp dụng cho SummaryItem — lỗi hạ tầng khác với "sai"."""

    async def gia_lap_loi(llm, prompt, *, ten):
        raise RuntimeError("LLM down")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", gia_lap_loi)

    critic = QualitativeCritic()
    ket_qua = await critic.cham(_fact(), {})

    assert ket_qua.confidence == 0.5
    assert ket_qua.dat is False, "vẫn cần duyệt vì chưa kiểm chứng được, không phải vì sai"


# --------------------------------------------------------------- FactValidator (gộp cả 2 tầng)


@pytest.mark.asyncio
async def test_khong_co_due_date_khong_phai_decision_commitment_thi_giu_1_0(monkeypatch):
    async def khong_duoc_goi(llm, prompt, *, ten):
        raise AssertionError("Tier 2 không được gọi cho type=info")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", khong_duoc_goi)

    seg = _seg("S1", "ngân sách dưới 50 USD mỗi tháng")
    fact = _fact(type="info", content="Ngân sách Modal dưới 50 USD/tháng", due_date="")

    out = await FactValidator({"S1": seg}).ap_dung([fact])

    assert out[0].confidence == 1.0
    assert out[0].needs_review is False


@pytest.mark.asyncio
async def test_chi_tier1_ap_dung_khi_khong_phai_decision_commitment(monkeypatch):
    async def khong_duoc_goi(llm, prompt, *, ten):
        raise AssertionError("risk không có trục cam kết, Tier 2 không được gọi")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", khong_duoc_goi)

    seg = _seg("S1", "rủi ro thiếu GPU trong quý tới")
    fact = _fact(
        type="risk",
        content="Rủi ro thiếu GPU trong quý 3 năm 2027",
        due_date="2027-09-30",
        evidence=[Evidence(segment_id="S1", quote="rủi ro thiếu GPU trong quý tới")],
    )

    out = await FactValidator({"S1": seg}).ap_dung([fact])

    assert out[0].needs_review is True
    assert out[0].review_fields == ["due_date"]
    assert out[0].confidence == 0.5


@pytest.mark.asyncio
async def test_ca_hai_tang_cung_ap_dung_lay_confidence_thap_hon(monkeypatch):
    """commitment vừa có due_date suy diễn (Tier 1: 0.5) vừa được Tier 2 chấm 0.2
    (giả định/chưa chắc) — phải lấy 0.2, thận trọng hơn thắng."""

    async def gia_lap(llm, prompt, *, ten):
        return CommitmentAssessment(score=0.2, reasoning="Giả định, chưa xác nhận")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", gia_lap)

    seg = _seg("S1", "phấn đấu trong quý hai năm hai ngàn không trăm hai mươi bảy")
    fact = _fact(
        type="commitment",
        content="Phấn đấu hoàn thành trong quý hai năm 2027",
        due_date="2027-06-30",
        evidence=[Evidence(segment_id="S1", quote="phấn đấu trong quý hai năm 2027")],
    )

    out = await FactValidator({"S1": seg}).ap_dung([fact])

    assert out[0].confidence == 0.2
    assert out[0].needs_review is True
    assert set(out[0].review_fields) == {"due_date", "commitment_level"}


@pytest.mark.asyncio
async def test_dong_thuan_va_ngay_ro_rang_thi_giu_1_0(monkeypatch):
    async def gia_lap(llm, prompt, *, ten):
        return CommitmentAssessment(score=1.0, reasoning="Đã chốt rõ ràng")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", gia_lap)

    seg = _seg("S1", "chốt hoàn thành trước ngày ba mươi tháng sáu năm hai ngàn không trăm hai mươi sáu")
    fact = _fact(
        type="decision",
        content="Chốt hoàn thành trước 30/6/2026",
        due_date="2026-06-30",
        evidence=[Evidence(segment_id="S1", quote="trước ngày 30/6/2026")],
    )

    out = await FactValidator({"S1": seg}).ap_dung([fact])

    assert out[0].confidence == 1.0
    assert out[0].needs_review is False
    assert out[0].review_fields == []


@pytest.mark.asyncio
async def test_ap_dung_cho_nhieu_fact_song_song(monkeypatch):
    async def gia_lap(llm, prompt, *, ten):
        return CommitmentAssessment(score=1.0, reasoning="ok")

    monkeypatch.setattr("src.agents.nodes.fact_extractor.ainvoke_ket_qua", gia_lap)

    facts = [_fact(type="decision", content=f"Fact {i}") for i in range(5)]
    out = await FactValidator({}).ap_dung(facts)

    assert len(out) == 5
    assert all(f.confidence == 1.0 for f in out)
