"""Regression tests cho bước hợp nhất decision xuyên ranh giới block."""

import pytest

from src.agents.formatting import Block, Segment
from src.agents.nodes import conclusion_consolidator, fact_extractor
from src.agents.nodes.analyst import Evidence
from src.agents.nodes.conclusion_consolidator import (
    ConclusionBatch,
    ConclusionConsolidator,
    ConclusionProposal,
)
from src.agents.nodes.fact_extractor import ExtractedFact


def _segments(texts: list[str]) -> list[Segment]:
    return [
        Segment(
            id=f"S{index}",
            start_ms=index * 1_000,
            end_ms=(index + 1) * 1_000,
            text_raw=text,
            text_cleaned=text,
            block_id=f"B{index // 3 + 1}",
        )
        for index, text in enumerate(texts)
    ]


def _blocks(segments: list[Segment], count: int = 3) -> list[Block]:
    return [
        Block(
            id=f"B{index + 1}",
            header=f"Block {index + 1}",
            start_ms=index * 3_000,
            end_ms=(index + 1) * 3_000,
            segments=[segment for segment in segments if segment.block_id == f"B{index + 1}"],
        )
        for index in range(count)
    ]


def _co_cua_so(text: str) -> bool:
    segments = _segments([text])
    return bool(ConclusionConsolidator(segments, _blocks(segments, count=1)).tim_cua_so())


async def _keep_validator(self, facts):
    return facts


def test_tu_khoa_dong_y_co_chu_d_khop():
    assert _co_cua_so("Chúng ta đồng ý phương án B.")


@pytest.mark.parametrize(
    "text",
    ["Tôi chợt nhớ ra.", "Đây là câu chót rồi.", "Nó chọt vào đây.", "Anh ấy duyệt binh hôm qua."],
)
def test_tu_khoa_khong_khop_cac_cum_khac_nghia(text):
    assert not _co_cua_so(text)


@pytest.mark.parametrize(
    "text",
    ["Vậy chốt nhé.", "Cả nhóm thống nhất phương án.", "Phương án đã duyệt."],
)
def test_tu_khoa_hop_le_van_khop(text):
    assert _co_cua_so(text)


@pytest.mark.asyncio
async def test_cross_block_chot_bang_dai_tu_tao_decision_tu_du_nghia(monkeypatch):
    segments = _segments(
        [
            "Mình đang bàn phương án kho dữ liệu.",
            "Có hai lựa chọn cần cân nhắc.",
            "PostgreSQL phù hợp hơn vì đội đã vận hành quen.",
            "Ngân sách hiện tại vẫn giữ nguyên.",
            "Không còn ý kiến nào khác.",
            "Vậy chốt cái đó nhé.",
        ]
    )
    segments[4].block_id = "B3"
    segments[5].block_id = "B3"
    blocks = _blocks(segments)

    async def no_map(_block):
        return []

    async def fake_ainvoke(_llm, prompt, **_kwargs):
        assert "PostgreSQL phù hợp hơn" in prompt
        assert "Vậy chốt cái đó nhé" in prompt
        return ConclusionBatch(
            facts=[
                ConclusionProposal(
                    topic="Chọn kho dữ liệu",
                    content="Nhóm chốt dùng PostgreSQL cho kho dữ liệu",
                    evidence=[Evidence(segment_id="S5", quote="Vậy chốt cái đó nhé.")],
                )
            ]
        )

    monkeypatch.setattr(fact_extractor, "_trich_trong_block", no_map)
    monkeypatch.setattr(conclusion_consolidator, "get_structured_llm", lambda *_a, **_k: object())
    monkeypatch.setattr(conclusion_consolidator, "ainvoke_ket_qua", fake_ainvoke)
    monkeypatch.setattr(fact_extractor.FactValidator, "ap_dung", _keep_validator)

    facts, _ = await fact_extractor.extract_facts(segments, blocks)

    assert [(fact.type, fact.content) for fact in facts] == [
        ("decision", "Nhóm chốt dùng PostgreSQL cho kho dữ liệu")
    ]


@pytest.mark.asyncio
async def test_decision_da_duoc_map_bat_thi_khong_nhan_ban(monkeypatch):
    segments = _segments(["Nhóm thống nhất dùng PostgreSQL.", "Tiếp tục.", "Kết thúc."])
    blocks = _blocks(segments)
    existing = ExtractedFact(
        type="decision",
        topic="Chọn kho dữ liệu",
        content="Nhóm thống nhất dùng PostgreSQL",
        evidence=[Evidence(segment_id="S0", quote="Nhóm thống nhất dùng PostgreSQL.")],
    )

    async def fake_map(block):
        return [existing] if block.id == "B1" else []

    async def fake_ainvoke(_llm, prompt, **_kwargs):
        assert "decision|Chọn kho dữ liệu|Nhóm thống nhất dùng PostgreSQL" in prompt
        return ConclusionBatch(
            facts=[ConclusionProposal.model_validate(existing.model_dump())]
        )

    monkeypatch.setattr(fact_extractor, "_trich_trong_block", fake_map)
    monkeypatch.setattr(conclusion_consolidator, "get_structured_llm", lambda *_a, **_k: object())
    monkeypatch.setattr(conclusion_consolidator, "ainvoke_ket_qua", fake_ainvoke)
    monkeypatch.setattr(fact_extractor.FactValidator, "ap_dung", _keep_validator)

    facts, warnings = await fact_extractor.extract_facts(segments, blocks)

    assert [fact.content for fact in facts] == ["Nhóm thống nhất dùng PostgreSQL"]
    assert any("trùng nội dung" in warning for warning in warnings)


@pytest.mark.asyncio
@pytest.mark.parametrize("llm_result", ["empty", "raise"])
async def test_llm_rong_hoac_loi_van_giu_ket_qua_map(monkeypatch, llm_result):
    segments = _segments(["Thông tin đã ghi nhận.", "Vậy chốt như thế nhé.", "Kết thúc."])
    blocks = _blocks(segments)
    existing = ExtractedFact(
        type="info",
        topic="Hiện trạng",
        content="Hệ thống đã ghi nhận thông tin",
        evidence=[Evidence(segment_id="S0", quote="Thông tin đã ghi nhận.")],
    )

    async def fake_map(block):
        return [existing] if block.id == "B1" else []

    async def fake_ainvoke(*_args, **_kwargs):
        if llm_result == "raise":
            raise RuntimeError("LLM unavailable")
        return ConclusionBatch()

    monkeypatch.setattr(fact_extractor, "_trich_trong_block", fake_map)
    monkeypatch.setattr(conclusion_consolidator, "get_structured_llm", lambda *_a, **_k: object())
    monkeypatch.setattr(conclusion_consolidator, "ainvoke_ket_qua", fake_ainvoke)
    monkeypatch.setattr(fact_extractor.FactValidator, "ap_dung", _keep_validator)

    facts, _ = await fact_extractor.extract_facts(segments, blocks)

    assert [fact.content for fact in facts] == ["Hệ thống đã ghi nhận thông tin"]


@pytest.mark.asyncio
async def test_mot_block_khong_goi_consolidator(monkeypatch):
    segments = _segments(["Nhóm chốt dùng PostgreSQL."])
    block = Block(id="B1", header="Toàn bộ", start_ms=0, end_ms=1_000, segments=segments)
    calls = 0

    async def no_map(_block):
        return []

    async def should_not_run(self, existing_facts):
        nonlocal calls
        calls += 1
        return []

    monkeypatch.setattr(fact_extractor, "_trich_trong_block", no_map)
    monkeypatch.setattr(ConclusionConsolidator, "de_xuat", should_not_run)
    monkeypatch.setattr(fact_extractor.FactValidator, "ap_dung", _keep_validator)

    await fact_extractor.extract_facts(segments, [block])

    assert calls == 0


def test_cua_so_o_dau_va_cuoi_transcript_khong_vuot_bien():
    texts = ["Chốt phương án đầu tiên."] + ["Nội dung giữa."] * 8 + ["Duyệt phương án cuối."]
    segments = _segments(texts)
    blocks = _blocks(segments, count=4)
    consolidator = ConclusionConsolidator(segments, blocks)

    windows = consolidator.tim_cua_so()
    rendered = consolidator._render_windows(windows)

    assert windows == [(0, 4), (6, 10)]
    assert "[S0 | 00:00] Chốt phương án đầu tiên." in rendered
    assert "[S9 | 00:09] Duyệt phương án cuối." in rendered
