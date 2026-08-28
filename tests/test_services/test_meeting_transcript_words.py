from __future__ import annotations

from src.services.meeting_transcript_words import build_canonical_segment_drafts


def test_canonical_word_metadata_survives_segment_grouping() -> None:
    drafts = build_canonical_segment_drafts(
        [
            {"text": "hiệu", "start_ms": 1000, "end_ms": 1300, "p": 0.91},
            {"text": "năng.", "start_ms": 1300, "end_ms": 1700, "p": 0.21},
        ]
    )

    assert len(drafts) == 1
    assert drafts[0]["text"] == "hiệu năng."
    assert drafts[0]["confidence"] == 0.21
    assert drafts[0]["needs_review"] is True
    assert drafts[0]["words"] == [
        {"text": "hiệu", "start_ms": 1000, "end_ms": 1300, "p": 0.91},
        {"text": "năng.", "start_ms": 1300, "end_ms": 1700, "p": 0.21},
    ]


def test_missing_word_confidence_is_not_fabricated() -> None:
    drafts = build_canonical_segment_drafts(
        [{"text": "xin chào", "start_ms": 0, "end_ms": 500, "p": None}]
    )

    assert drafts[0]["confidence"] is None
    assert drafts[0]["needs_review"] is False
    assert drafts[0]["words"][0]["p"] is None
