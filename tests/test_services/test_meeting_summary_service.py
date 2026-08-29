"""Test nối transcript họp → multi-agent (mock LLM, không gọi DeepSeek)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from src.core.exceptions import BadRequestError
from src.db.enums import ClaimType, FactSourceType, MeetingStatus, UserRole
from src.db.models import Citation, Fact, Meeting, SummaryItem, TranscriptSegment, User
from src.db.models.meeting_security import MeetingTranscriptReview
from src.models.operation import OperationSourceType, OperationStateResponse, OperationType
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
        id=uuid.uuid4(),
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
        tr.segments[0].text_cleaned = "Nam chốt dùng DeepSeek"
        tr.segments[1].text_cleaned = "Lan nhận viết tài liệu"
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
    monkeypatch.setattr(meeting_summary_service, "_ghi_ket_qua", lambda *args: None)
    monkeypatch.setattr(meeting_summary_service, "_xoa_ket_qua_meeting", lambda *args: None)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    fake_db = SimpleNamespace(commit=lambda: None)
    out = meeting_summary_service.summarize_meeting(fake_db, user, meeting.id)
    assert out.status == "done"
    assert out.overview.startswith("Nhóm chốt")
    assert captured["source"] == "meeting"
    assert captured["starts"] == [0, 5000]
    assert captured["texts"][0].startswith("Nam")
    assert captured["texts"][1].startswith("Lan")
    cleaned_by_start = {row.start_ms: row.text_cleaned for row in rows}
    assert cleaned_by_start[0] == "Nam chốt dùng DeepSeek"
    assert cleaned_by_start[5000] == "Lan nhận viết tài liệu"
    assert (tmp_path / str(meeting.id) / "summary.json").is_file()

    again = meeting_summary_service.get_meeting_summary(fake_db, user, meeting.id)
    assert again.status == "done"
    assert again.overview == out.overview


def test_start_xep_hang_processing_khong_chan_request(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    rows = [_seg(0, 4000, "Nam chốt DeepSeek", user.id)]
    enqueued: dict = {}

    class FakeQueue:
        def enqueue(self, function, *args, **kwargs):
            enqueued["function"] = function
            enqueued["args"] = args
            enqueued["kwargs"] = kwargs
            return SimpleNamespace(id="rq-summary-1")

    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: rows)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)
    monkeypatch.setattr(meeting_summary_service, "get_queue", lambda: FakeQueue())
    monkeypatch.setattr(meeting_summary_service, "get_settings", lambda: SimpleNamespace(rq_max_retry=2))
    run_id = uuid.uuid4()
    operation = SimpleNamespace(run_id=run_id)
    active_operation = OperationStateResponse(
        run_id=run_id,
        operation_type=OperationType.SUMMARY,
        source_type=OperationSourceType.MEETING,
        source_id=meeting.id,
        status=meeting_summary_service.OperationStatus.QUEUED,
        progress_stage="Đang chờ trong hàng đợi tóm tắt",
    )
    operation_reads = 0

    def current_operation(*args):
        nonlocal operation_reads
        operation_reads += 1
        return None if operation_reads == 1 else active_operation

    monkeypatch.setattr(
        meeting_summary_service.operation_service,
        "get_current_operation",
        current_operation,
    )
    monkeypatch.setattr(
        meeting_summary_service.operation_service,
        "create_operation",
        lambda **kwargs: operation,
    )
    monkeypatch.setattr(
        meeting_summary_service.operation_service,
        "attach_rq_job",
        lambda *args: None,
    )
    monkeypatch.setattr(
        meeting_summary_service.operation_service,
        "check_active",
        lambda *args: operation,
    )
    monkeypatch.setattr(
        meeting_summary_service.operation_service,
        "set_progress",
        lambda *args: None,
    )

    fake_db = SimpleNamespace(get=lambda *args: None, commit=lambda: None)

    out = meeting_summary_service.start_meeting_summary(fake_db, user, meeting.id)
    assert out.status == "processing"
    assert out.progress_pct == 50
    assert "hàng đợi" in (out.progress_stage or "")
    assert enqueued["function"] is meeting_summary_service._run_summary_job
    assert enqueued["args"] == (user.id, meeting.id, False, run_id)

    again = meeting_summary_service.start_meeting_summary(fake_db, user, meeting.id)
    assert again.status == "processing"


def test_start_summary_waits_for_canonical_recording_transcript(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    meeting.progress_stage = "transcribing"
    monkeypatch.setattr(
        meeting_summary_service.meeting_service,
        "_load_meeting",
        lambda db, mid: meeting,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_require_meeting_member",
        lambda m, u: None,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_load_segments",
        lambda db, mid: [
            _seg(0, 500, "live UX text must not be summarized", user.id)
        ],
    )
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    out = meeting_summary_service.start_meeting_summary(None, user, meeting.id)

    assert out.status == "processing"
    assert out.segment_count == 0
    assert out.progress_stage == "Transcript chuẩn đang được tạo từ bản ghi"


def test_summarize_khong_co_transcript_thi_400(monkeypatch, tmp_path):
    user = _user()
    meeting = _meeting(user.id)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: [])
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    with pytest.raises(BadRequestError, match="Chưa có transcript"):
        meeting_summary_service.summarize_meeting(None, user, meeting.id)


def test_summarize_persist_fact_summary_va_citation_cho_meeting(
    db_session, monkeypatch, tmp_path
):
    user = User(
        email="meeting-summary@example.com",
        full_name="Host Meeting",
        role=UserRole.USER,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Họp persist agent",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db_session.add(meeting)
    db_session.flush()
    first_segment = TranscriptSegment(
        meeting_id=meeting.id,
        start_ms=0,
        end_ms=1500,
        text_raw="Nhóm chốt dùng DeepSeek",
        speaker_label="Host Meeting",
        speaker_user_id=user.id,
    )
    second_segment = TranscriptSegment(
        meeting_id=meeting.id,
        start_ms=1500,
        end_ms=3000,
        text_raw="Lan nhận viết tài liệu",
        speaker_label="Lan",
    )
    db_session.add_all([first_segment, second_segment])
    db_session.add(
        MeetingTranscriptReview(
            meeting_id=meeting.id,
            reviewed_at=datetime.now(UTC),
            reviewed_by=user.id,
        )
    )
    db_session.commit()

    async def fake_pipeline(_transcript, **_kwargs):
        return {
            "summary": {
                "overview": "Nhóm chốt dùng DeepSeek.",
                "items": [
                    {
                        "topic": "Quyết định",
                        "content": "Nhóm chốt dùng DeepSeek",
                        "evidence": [
                            {"segment_id": "S0", "quote": "chốt dùng DeepSeek"}
                        ],
                    }
                ],
            },
            "critique": [],
            "facts": [
                {
                    "type": "decision",
                    "content": "Lan nhận viết tài liệu",
                    "evidence": [
                        {"segment_id": "S1", "quote": "Lan nhận viết tài liệu"}
                    ],
                }
            ],
            "highlights": [],
            "pipeline_error": None,
        }

    monkeypatch.setattr(
        meeting_summary_service.meeting_service,
        "_load_meeting",
        lambda db, mid: meeting,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_service,
        "_duration_sec",
        lambda _meeting: 2,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_require_meeting_member",
        lambda _meeting, _user: None,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_load_segments",
        lambda db, mid: [first_segment, second_segment],
    )
    monkeypatch.setattr(meeting_summary_service, "run_meeting_pipeline", fake_pipeline)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)
    monkeypatch.setattr("src.services.embedding.gan_embedding_facts", lambda db, rows: None)

    out = meeting_summary_service.summarize_meeting(db_session, user, meeting.id)

    assert out.status == "done"
    db_session.refresh(meeting)
    assert meeting.overview == "Nhóm chốt dùng DeepSeek."
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Fact)
            .where(
                Fact.source_type == FactSourceType.MEETING.value,
                Fact.source_id == meeting.id,
            )
        )
        == 1
    )
    summary_item = db_session.scalar(
        select(SummaryItem).where(SummaryItem.meeting_id == meeting.id)
    )
    assert summary_item is not None
    assert summary_item.job_id is None
    summary_citation = db_session.scalar(
        select(Citation).where(Citation.claim_type == ClaimType.SUMMARY_ITEM)
    )
    fact_citation = db_session.scalar(
        select(Citation).where(Citation.claim_type == ClaimType.FACT)
    )
    assert summary_citation is not None
    assert summary_citation.source_id == first_segment.id
    assert fact_citation is not None
    assert fact_citation.source_id == second_segment.id

    meeting_summary_service.summarize_meeting(db_session, user, meeting.id)

    assert (
        db_session.scalar(
            select(func.count()).select_from(Fact).where(
                Fact.source_type == FactSourceType.MEETING.value,
                Fact.source_id == meeting.id,
            )
        )
        == 1
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(SummaryItem)
            .where(SummaryItem.meeting_id == meeting.id)
        )
        == 1
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Citation)
            .where(Citation.claim_type.in_([ClaimType.SUMMARY_ITEM, ClaimType.FACT]))
        )
        == 2
    )


def test_citation_bo_qua_segment_rong_khong_lech_id(db_session, monkeypatch, tmp_path):
    user = User(
        email="meeting-citation-gap@example.com",
        full_name="Host Citation Gap",
        role=UserRole.USER,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Họp có đoạn rỗng",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db_session.add(meeting)
    db_session.flush()
    first_segment = TranscriptSegment(
        meeting_id=meeting.id,
        start_ms=0,
        end_ms=1000,
        text_raw="Mở đầu cuộc họp",
        speaker_label="Host",
    )
    empty_segment = TranscriptSegment(
        meeting_id=meeting.id,
        start_ms=1000,
        end_ms=2000,
        text_raw=" ",
        speaker_label="Host",
    )
    quoted_segment = TranscriptSegment(
        meeting_id=meeting.id,
        start_ms=2000,
        end_ms=3000,
        text_raw="Lan nhận viết tài liệu",
        speaker_label="Lan",
    )
    db_session.add_all([first_segment, empty_segment, quoted_segment])
    db_session.add(
        MeetingTranscriptReview(
            meeting_id=meeting.id,
            reviewed_at=datetime.now(UTC),
            reviewed_by=user.id,
        )
    )
    db_session.commit()

    async def fake_pipeline(_transcript, **_kwargs):
        return {
            "summary": None,
            "critique": [],
            "facts": [
                {
                    "type": "commitment",
                    "content": "Lan nhận viết tài liệu",
                    "evidence": [
                        {"segment_id": "S1", "quote": "Lan nhận viết tài liệu"}
                    ],
                }
            ],
            "highlights": [],
            "pipeline_error": None,
        }

    monkeypatch.setattr(
        meeting_summary_service.meeting_service,
        "_load_meeting",
        lambda db, mid: meeting,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_service,
        "_duration_sec",
        lambda _meeting: 3,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_require_meeting_member",
        lambda _meeting, _user: None,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_load_segments",
        lambda db, mid: [first_segment, empty_segment, quoted_segment],
    )
    monkeypatch.setattr(meeting_summary_service, "run_meeting_pipeline", fake_pipeline)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)
    monkeypatch.setattr("src.services.embedding.gan_embedding_facts", lambda db, rows: None)

    meeting_summary_service.summarize_meeting(db_session, user, meeting.id)

    fact = db_session.scalar(
        select(Fact).where(
            Fact.source_type == FactSourceType.MEETING.value,
            Fact.source_id == meeting.id,
        )
    )
    assert fact is not None
    citation = db_session.scalar(
        select(Citation).where(
            Citation.claim_type == ClaimType.FACT,
            Citation.claim_id == fact.id,
        )
    )
    assert citation is not None
    assert citation.source_id == quoted_segment.id


def test_summarize_bo_qua_curator_khi_da_co_text_cleaned_du(monkeypatch, tmp_path):
    """§21/§36.5 — mọi đoạn đã có `text_cleaned` hợp lệ (Curator nền chạy ở End Meeting) thì
    `run_meeting_pipeline` phải nhận `skip_curator=True`, không gọi Curator lần thứ hai."""
    user = _user()
    meeting = _meeting(user.id)
    rows = [_seg(0, 4000, "Nam chốt dùng DeepSeek", user.id)]
    rows[0].text_cleaned = "Nam chốt dùng DeepSeek"  # Curator nền đã chạy trước đó

    captured: dict = {}

    async def fake_pipeline(tr, **kwargs):
        captured["skip_curator"] = kwargs.get("skip_curator")
        captured["text_cleaned"] = [s.text_cleaned for s in tr.segments]
        return {
            "summary": {"overview": "ok", "items": []},
            "highlights": [],
            "facts": [],
            "fact_warnings": [],
            "pipeline_error": None,
        }

    async def fake_facts(segments, blocks):
        return [], []

    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_duration_sec", lambda m: 4)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: rows)
    monkeypatch.setattr(meeting_summary_service, "run_meeting_pipeline", fake_pipeline)
    monkeypatch.setattr(meeting_summary_service, "extract_facts", fake_facts)
    monkeypatch.setattr(meeting_summary_service, "_ghi_ket_qua", lambda *args: None)
    monkeypatch.setattr(meeting_summary_service, "_xoa_ket_qua_meeting", lambda *args: None)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    fake_db = SimpleNamespace(commit=lambda: None)
    meeting_summary_service.summarize_meeting(fake_db, user, meeting.id)

    assert captured["skip_curator"] is True
    # transcript đã dựng đúng text_cleaned từ DB — không phải chuỗi rỗng mặc định.
    assert captured["text_cleaned"] == ["Nam chốt dùng DeepSeek"]


def test_summarize_khong_bo_qua_curator_khi_con_doan_chua_sach(monkeypatch, tmp_path):
    """Chỉ MỘT đoạn thiếu `text_cleaned` cũng phải chạy Curator đầy đủ như bình thường —
    không được để lọt một đoạn chưa qua Curator."""
    user = _user()
    meeting = _meeting(user.id)
    rows = [
        _seg(0, 4000, "Nam chốt dùng DeepSeek", user.id),
        _seg(4000, 8000, "Lan viết tài liệu", user.id),
    ]
    rows[0].text_cleaned = "Nam chốt dùng DeepSeek"
    # rows[1].text_cleaned vẫn rỗng — mô phỏng Curator nền chưa kịp xong / lỗi một phần.

    captured: dict = {}

    async def fake_pipeline(tr, **kwargs):
        captured["skip_curator"] = kwargs.get("skip_curator")
        return {
            "summary": {"overview": "ok", "items": []},
            "highlights": [],
            "facts": [],
            "fact_warnings": [],
            "pipeline_error": None,
        }

    async def fake_facts(segments, blocks):
        return [], []

    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_duration_sec", lambda m: 8)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_require_meeting_member", lambda m, u: None)
    monkeypatch.setattr(meeting_summary_service.meeting_transcript_service, "_load_segments", lambda db, mid: rows)
    monkeypatch.setattr(meeting_summary_service, "run_meeting_pipeline", fake_pipeline)
    monkeypatch.setattr(meeting_summary_service, "extract_facts", fake_facts)
    monkeypatch.setattr(meeting_summary_service, "_ghi_ket_qua", lambda *args: None)
    monkeypatch.setattr(meeting_summary_service, "_xoa_ket_qua_meeting", lambda *args: None)
    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)

    fake_db = SimpleNamespace(commit=lambda: None)
    meeting_summary_service.summarize_meeting(fake_db, user, meeting.id)

    assert captured["skip_curator"] is False
