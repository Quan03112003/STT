"""Kiểm tra validate biên bản Fact Extractor — không cần LLM."""

from src.agents.formatting import Segment
from src.agents.nodes.analyst import Evidence
from src.agents.nodes.fact_extractor import (
    ExtractedFact,
    _khur_trung_trong_lan,
    validate_fact_evidence,
)


def _seg(sid: str) -> Segment:
    return Segment(id=sid, start_ms=0, end_ms=1000, text_raw="nội dung gốc")


def _fact(**kwargs) -> ExtractedFact:
    base = dict(
        type="decision",
        topic="Chọn LLM",
        content="Nhóm chốt dùng DeepSeek",
        evidence=[Evidence(segment_id="S1", quote="chốt DeepSeek")],
    )
    base.update(kwargs)
    return ExtractedFact(**base)


def test_validate_giu_fact_hop_le():
    out, warn = validate_fact_evidence([_fact()], [_seg("S1"), _seg("S2")])
    assert len(out) == 1
    assert out[0].topic == "Chọn LLM"
    assert warn == []


def test_validate_bo_ma_doan_bia():
    facts = [
        _fact(
            type="risk",
            topic="Embedding",
            content="Thiếu embedding",
            evidence=[
                Evidence(segment_id="S1", quote="ok"),
                Evidence(segment_id="S99", quote="bia"),
            ],
        ),
        _fact(
            type="info",
            topic="Bịa",
            content="Chỉ có mã bịa",
            evidence=[Evidence(segment_id="S99", quote="bia")],
        ),
    ]
    out, warn = validate_fact_evidence(facts, [_seg("S1")])
    assert len(out) == 1
    assert out[0].content == "Thiếu embedding"
    assert [e.segment_id for e in out[0].evidence] == ["S1"]
    assert any("mất sạch" in w for w in warn)


def test_validate_commitment_thieu_owner_canh_bao_nhung_giu():
    f = _fact(
        type="commitment",
        topic="STT",
        content="Sẽ fine-tune PhoWhisper trước 15/9",
        owner_name="",
        due_date="2026-09-15",
    )
    out, warn = validate_fact_evidence([f], [_seg("S1")])
    assert len(out) == 1
    assert out[0].due_date == "2026-09-15"
    assert any("thiếu owner_name" in w for w in warn)


def test_validate_due_date_sai_dinh_dang_thi_xoa():
    f = _fact(due_date="15 tháng 9")
    out, warn = validate_fact_evidence([f], [_seg("S1")])
    assert out[0].due_date == ""
    assert any("YYYY-MM-DD" in w for w in warn)


def test_validate_thieu_topic_gan_tam():
    f = ExtractedFact.model_construct(
        type="info",
        topic="  ",
        content="Ngân sách Modal dưới 50 USD mỗi tháng",
        owner_name="",
        due_date="",
        evidence=[Evidence(segment_id="S1", quote="50 USD")],
    )
    out, warn = validate_fact_evidence([f], [_seg("S1")])
    assert len(out) == 1
    assert out[0].topic.startswith("Ngân sách")
    assert any("thiếu topic" in w for w in warn)


def test_validate_bo_type_khong_hop_le():
    bad = ExtractedFact.model_construct(
        type="nonsense",
        topic="X",
        content="type sai",
        owner_name="",
        due_date="",
        evidence=[Evidence(segment_id="S1", quote="x")],
    )
    out, warn = validate_fact_evidence([_fact(), bad], [_seg("S1")])
    assert len(out) == 1
    assert any("type không hợp lệ" in w for w in warn)


def test_khur_trung_content_khong_phan_biet_hoa_thuong():
    a = _fact(content="Nhóm chốt DeepSeek")
    b = _fact(content="nhóm chốt deepseek")
    out, warn = _khur_trung_trong_lan([a, b])
    assert len(out) == 1
    assert any("trùng nội dung" in w for w in warn)


def test_validate_khong_dung_toi_confidence_needs_review():
    """`validate_fact_evidence` CHỈ kiểm cấu trúc — chấm điểm là việc của `FactValidator`
    (test riêng ở test_fact_validator.py). Ghim lại ranh giới này để không ai vô tình
    nhét logic chấm điểm ngược trở lại đây."""
    f = _fact(due_date="2027-06-30")  # ngày suy diễn, KHÔNG segment nào nói tới
    out, _ = validate_fact_evidence([f], [_seg("S1")])
    assert out[0].needs_review is False, "validate_fact_evidence không được tự chấm needs_review"
    assert out[0].confidence == 1.0, "validate_fact_evidence không được tự chấm confidence"
