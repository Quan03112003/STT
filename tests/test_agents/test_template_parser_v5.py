from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.agents.nodes import template_parser as tp
from src.agents.nodes.placeholder_scanner import PlaceholderHit, PlaceholderPosition
from src.services.modal_templateparser_v5 import (
    TemplateCandidate,
    TemplatePrediction,
    normalize_prediction,
)


def _hit(raw: str = "........") -> PlaceholderHit:
    return PlaceholderHit(raw, "Chủ trì: ", "", PlaceholderPosition(para_index=0), context_dong_truoc="Biên bản")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("MEETING_SECRETARY", "MINUTES_RECORDER"),
        ("MINUTES_TAKER", "MINUTES_RECORDER"),
        ("AUTHOR", "DOCUMENT_AUTHOR"),
        ("MEETING_MINUTES_AUTHOR", "DOCUMENT_AUTHOR"),
    ],
)
def test_role_normalization(raw, expected):
    # `field_key` + `field_type` là bắt buộc khi `is_placeholder=True` (xem
    # `TemplatePrediction.validate_semantics`). Test này chỉ quan tâm ánh xạ vai trò nên
    # truyền giá trị tối thiểu hợp lệ cho hai trường đó.
    out = normalize_prediction(
        TemplatePrediction(
            is_placeholder=True,
            field_key="chu_tri",
            field_type="text",
            person_role=raw,
        )
    )
    assert out.raw_person_role == raw
    assert out.normalized_person_role == expected


def test_candidate_contract_rejects_extra_fields():
    with pytest.raises(ValidationError):
        TemplateCandidate(raw="x", context_before="", previous_line="", context_after="", richer_context="forbidden")


def test_prediction_requires_strict_boolean():
    with pytest.raises(ValidationError):
        TemplatePrediction.model_validate({"is_placeholder": "maybe"})


@pytest.mark.asyncio
async def test_qwen_failure_falls_back_to_deepseek(monkeypatch):
    parser = tp.TemplateFieldParser()
    monkeypatch.setattr(
        tp,
        "get_settings",
        lambda: SimpleNamespace(
            template_parser_compare=False, template_parser_backend="qwen_v5", template_parser_fallback_deepseek=True
        ),
    )

    async def broken(_hits):
        raise TimeoutError("Modal timeout")

    async def deep(_hits):
        return [
            tp.ParsedField(
                field_key="chu_tri",
                label="Chủ trì",
                field_type="text",
                order_index=0,
                detected_by="heuristic",
                hit_index=0,
            )
        ]

    monkeypatch.setattr(parser, "_qwen_predictions", broken)
    monkeypatch.setattr(parser, "_suy_ten_tu_hit", deep)
    assert (await parser._classify_hits([_hit()]))[0].field_key == "chu_tri"


@pytest.mark.asyncio
async def test_compare_same_hit_and_no_fill(monkeypatch):
    parser = tp.TemplateFieldParser()
    seen = []
    monkeypatch.setattr(tp, "get_settings", lambda: SimpleNamespace(template_parser_backend="deepseek"))

    async def deep(hits):
        seen.append(hits[0])
        return [
            tp.ParsedField(
                field_key="nguoi_dai_dien",
                label="x",
                field_type="text",
                order_index=0,
                detected_by="heuristic",
                hit_index=0,
            )
        ]

    async def qwen(hits):
        seen.append(hits[0])
        return [tp.TruongSuyDoan(index=0, is_placeholder=True, field_key="chu_tri")]

    monkeypatch.setattr(parser, "_suy_ten_tu_hit", deep)
    monkeypatch.setattr(parser, "_qwen_predictions", qwen)
    active = await parser._compare_hits([_hit()])
    assert seen[0] is seen[1]
    assert active[0].field_key == "nguoi_dai_dien"
    assert parser.last_comparison.summary["different_field_key"] == 1


@pytest.mark.asyncio
async def test_decorative_rejection_is_visible(monkeypatch):
    parser = tp.TemplateFieldParser()
    monkeypatch.setattr(tp, "get_settings", lambda: SimpleNamespace(template_parser_backend="deepseek"))

    async def deep(_):
        return [
            tp.ParsedField(
                field_key="trang_tri", label="x", field_type="text", order_index=0, detected_by="heuristic", hit_index=0
            )
        ]

    async def qwen(_):
        return [tp.TruongSuyDoan(index=0, is_placeholder=False)]

    monkeypatch.setattr(parser, "_suy_ten_tu_hit", deep)
    monkeypatch.setattr(parser, "_qwen_predictions", qwen)
    await parser._compare_hits([_hit("________")])
    assert parser.last_comparison.candidates[0]["diff"]["is_placeholder_changed"] is True


def test_terminal_log_prints_both_backends_for_every_candidate(caplog):
    report = tp.TemplateComparison(
        source_file="form.docx",
        active_backend="qwen_v5",
        summary={"scanner_candidates": 1},
        candidates=[
            {
                "candidate_index": 0,
                "input": {
                    "previous_line": "Biên bản",
                    "context_before": "Chủ trì: ",
                    "raw": "........",
                    "context_after": "",
                },
                "deepseek": {"is_placeholder": True, "field_key": "nguoi_dai_dien"},
                "qwen_v5": {"is_placeholder": True, "field_key": "chu_tri"},
                "diff": {"field_key_changed": True},
            }
        ],
    )
    with caplog.at_level("INFO"):
        tp.TemplateFieldParser._log_comparison(report)
    output = caplog.text
    assert "DeepSeek" in output
    assert "Qwen V5 <-- ACTIVE" in output
    assert "nguoi_dai_dien" in output
    assert "chu_tri" in output
