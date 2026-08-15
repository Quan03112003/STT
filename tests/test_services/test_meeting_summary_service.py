"""Test nối transcript họp → multi-agent (mock LLM, không gọi DeepSeek)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from src.core.exceptions import BadRequestError
from src.services import meeting_summary_service


def _user() -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), full_name="Host Test")


def _meeting(host_id: uuid.UUID) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        title="Họp sprint",
        host_id=host_id,
        started_at=None,
        ended_at=None,
    )


def _seg(start_ms: int, end_ms: int, text: str, user_id: uuid.UUID):
    return SimpleNamespace(
        start_ms=start_ms,
        end_ms=end_ms,
        text_raw=text,
        text_cleaned="",
        speaker_label="Host - A",
        speaker_user_id=user_id,
    )


def test_get_summary_empty_khi_chua_co_segment(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: [])
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    out = meeting_summary_service.get_meeting_summary(None, user, meeting.id)
    assert out.status == "empty"
    assert out.segment_count == 0
    assert out.overview is None


def test_get_summary_ready_khi_co_segment_chua_chay_pipeline(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    rows = [
        _seg(8000, 12000, "Lan nhận việc docs", user.id),
        _seg(0, 3000, "Nam chốt dùng DeepSeek", user.id),
    ]
    # service đọc rows đã sort từ _load_segments — giả lập đúng thứ tự start_ms
    rows_sorted = sorted(rows, key=lambda r: r.start_ms)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: rows_sorted)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    out = meeting_summary_service.get_meeting_summary(None, user, meeting.id)
    assert out.status == "ready"
    assert out.segment_count == 2
    assert out.start_ms == 0
    assert out.end_ms == 12000


def test_summarize_sap_xep_start_ms_va_luu_json(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    other = uuid.uuid4()
    rows = [
        _seg(5000, 9000, "Lan sẽ viết tài liệu", other),
        _seg(0, 4000, "Nam chốt dùng DeepSeek", user.id),
    ]
    captured: dict = {}

    async def fake_pipeline(tr, **kwargs):
        captured["ids"] = [s.id for s in tr.segments]
        captured["starts"] = [s.start_ms for s in tr.segments]
        captured["texts"] = [s.text_raw for s in tr.segments]
        captured["source"] = tr.source_type
        return {
            "summary": {
                "overview": "Nhóm chốt DeepSeek, Lan viết docs.",
                "items": [{"topic": "Quyết định", "content": "Chốt DeepSeek", "evidence": []}],
            },
            "highlights": [{"start_ms": 0, "end_ms": 4000, "label": "Chốt"}],
            "facts": [],
            "fact_warnings": ["bỏ qua: chỉ trích sự kiện từ audio_job"],
            "pipeline_error": None,
        }

    async def fake_facts(segments, blocks):
        return [], ["ok"]

    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_duration_sec", lambda m: 12)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_load_segments",
        lambda db, mid: sorted(rows, key=lambda r: r.start_ms),
    )
    monkeypatch.setattr(meeting_summary_service, "run_meeting_pipeline", fake_pipeline)
    monkeypatch.setattr(meeting_summary_service, "extract_facts", fake_facts)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    out = meeting_summary_service.summarize_meeting(None, user, meeting.id)
    assert out.status == "done"
    assert out.overview.startswith("Nhóm chốt")
    assert captured["source"] == "meeting"
    assert captured["starts"] == [0, 5000]
    assert captured["texts"][0].startswith("Nam")
    assert captured["texts"][1].startswith("Lan")
    assert (tmp_path / str(meeting.id) / "summary.json").is_file()

    again = meeting_summary_service.get_meeting_summary(None, user, meeting.id)
    assert again.status == "done"
    assert again.overview == out.overview


def test_start_xep_hang_processing_khong_chan_request(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    rows = [_seg(0, 4000, "Nam chốt DeepSeek", user.id)]
    started: dict = {}

    class FakeThread:
        def __init__(self, target, args=(), daemon=False):
            started["args"] = args

        def start(self):
            started["ok"] = True

    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: rows)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)
    monkeypatch.setattr(meeting_summary_service, "_jobs", set())
    monkeypatch.setattr(meeting_summary_service.threading, "Thread", FakeThread)

    out = meeting_summary_service.start_meeting_summary(None, user, meeting.id)
    assert out.status == "processing"
    assert out.progress_pct == 50
    assert "hàng đợi" in (out.progress_stage or "")
    assert started.get("ok") is True

    again = meeting_summary_service.start_meeting_summary(None, user, meeting.id)
    assert again.status == "processing"


def test_summarize_khong_co_transcript_thi_400(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: [])
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    with pytest.raises(BadRequestError, match="Chưa có transcript"):
        meeting_summary_service.summarize_meeting(None, user, meeting.id)
