from __future__ import annotations

import uuid
from datetime import UTC, datetime

from src.db.enums import MeetingStatus
from src.db.models import Meeting, TranscriptSegment, User
from src.services import meeting_finalization_service


def test_finalize_job_replaces_live_ux_text_with_canonical_batch(db_session, monkeypatch, tmp_path):
    user = User(email="finalizer@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    recording = tmp_path / "mix.mp3"
    recording.write_bytes(b"audio")
    meeting = Meeting(
        host_id=user.id,
        title="Finalize test",
        room_name=f"PHONG-{uuid.uuid4().hex}",
        status=MeetingStatus.ENDED,
        started_at=datetime.now(UTC),
        recording_object_key=str(recording),
    )
    db_session.add(meeting)
    db_session.commit()
    meeting_id = meeting.id
    db_session.add(
        TranscriptSegment(
            meeting_id=meeting_id,
            start_ms=0,
            end_ms=700,
            text_raw="live partial không ổn định",
        )
    )
    db_session.commit()

    monkeypatch.setattr(meeting_finalization_service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service,
        "meeting_has_stream_activity",
        lambda db, mid: True,
    )

    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service,
        "drain_meeting_stream",
        lambda db, mid: {"drained": True},
    )
    batch_called = []

    def fake_batch(mid):
        batch_called.append(mid)
        db_session.query(TranscriptSegment).filter_by(meeting_id=mid).delete()
        db_session.add(
            TranscriptSegment(
                meeting_id=mid,
                start_ms=0,
                end_ms=1000,
                text_raw="canonical từ recording",
            )
        )
        db_session.commit()

    monkeypatch.setattr(
        meeting_finalization_service,
        "transcribe_ended_meeting",
        fake_batch,
    )

    meeting_finalization_service.finalize_meeting_job(meeting_id)

    assert batch_called == [meeting_id]
    rows = db_session.query(TranscriptSegment).filter_by(meeting_id=meeting_id).all()
    assert [row.text_raw for row in rows] == ["canonical từ recording"]
    meeting = db_session.get(Meeting, meeting_id)
    assert meeting.progress_stage == "transcript_ready"
    assert meeting.progress_pct == 100


def test_finalize_job_skips_full_file_when_incremental_is_promoted(
    db_session,
    monkeypatch,
    tmp_path,
):
    from src.services import meeting_canonical_batch_service

    user = User(email="incremental@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    recording = tmp_path / "mix.mp3"
    recording.write_bytes(b"audio")
    meeting = Meeting(
        host_id=user.id,
        title="Incremental finalizer test",
        room_name=f"PHONG-{uuid.uuid4().hex}",
        status=MeetingStatus.ENDED,
        started_at=datetime.now(UTC),
        recording_object_key=str(recording),
    )
    db_session.add(meeting)
    db_session.commit()
    meeting_id = meeting.id

    monkeypatch.setattr(meeting_finalization_service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service,
        "meeting_has_stream_activity",
        lambda db, mid: False,
    )
    monkeypatch.setattr(
        meeting_canonical_batch_service,
        "finalize_incremental_canonical",
        lambda mid: {
            "enabled": True,
            "promoted": True,
            "metrics": {"invocations": 2, "full_file_rerun": False},
        },
    )
    full_file_calls = []
    monkeypatch.setattr(
        meeting_finalization_service,
        "transcribe_ended_meeting",
        lambda mid: full_file_calls.append(mid),
    )

    meeting_finalization_service.finalize_meeting_job(meeting_id)

    assert full_file_calls == []
    assert db_session.get(Meeting, meeting_id).progress_stage == "transcript_ready"


def test_curator_runs_after_canonical_transcript_and_persists_text_cleaned(
    db_session, monkeypatch, tmp_path
):
    """§18/§19 — Curator NỀN chạy sau khi canonical đã persist, không đợi user bấm Summary."""
    user = User(email="curator-auto@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    recording = tmp_path / "mix.mp3"
    recording.write_bytes(b"audio")
    meeting = Meeting(
        host_id=user.id,
        title="Curator auto test",
        room_name=f"PHONG-{uuid.uuid4().hex}",
        status=MeetingStatus.ENDED,
        started_at=datetime.now(UTC),
        recording_object_key=str(recording),
    )
    db_session.add(meeting)
    db_session.commit()
    meeting_id = meeting.id

    monkeypatch.setattr(meeting_finalization_service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service, "meeting_has_stream_activity", lambda db, mid: False
    )

    def fake_full_file(mid):
        db_session.add(
            TranscriptSegment(meeting_id=mid, start_ms=0, end_ms=1000, text_raw="nam chốt deepseek")
        )
        db_session.commit()

    monkeypatch.setattr(meeting_finalization_service, "transcribe_ended_meeting", fake_full_file)

    curated_calls = []

    def fake_curate(segments, **kwargs):
        curated_calls.append([s.text_raw for s in segments])
        for segment in segments:
            segment.text_cleaned = segment.text_raw.replace("deepseek", "DeepSeek")
        return segments

    monkeypatch.setattr(meeting_finalization_service, "curate_segments_sync", fake_curate)

    meeting_finalization_service.finalize_meeting_job(meeting_id)

    assert curated_calls == [["nam chốt deepseek"]]
    row = db_session.query(TranscriptSegment).filter_by(meeting_id=meeting_id).one()
    assert row.text_raw == "nam chốt deepseek", "text_raw không bao giờ bị Curator đụng vào"
    assert row.text_cleaned == "nam chốt DeepSeek"
    assert db_session.get(Meeting, meeting_id).progress_stage == "transcript_ready"


def test_curator_failure_preserves_text_raw_and_does_not_fail_finalization(
    db_session, monkeypatch, tmp_path
):
    """§19 — Curator lỗi/timeout: text_raw còn nguyên, finalize vẫn báo hoàn tất."""
    user = User(email="curator-fail@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    recording = tmp_path / "mix.mp3"
    recording.write_bytes(b"audio")
    meeting = Meeting(
        host_id=user.id,
        title="Curator failure test",
        room_name=f"PHONG-{uuid.uuid4().hex}",
        status=MeetingStatus.ENDED,
        started_at=datetime.now(UTC),
        recording_object_key=str(recording),
    )
    db_session.add(meeting)
    db_session.commit()
    meeting_id = meeting.id

    monkeypatch.setattr(meeting_finalization_service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service, "meeting_has_stream_activity", lambda db, mid: False
    )

    def fake_full_file(mid):
        db_session.add(
            TranscriptSegment(meeting_id=mid, start_ms=0, end_ms=1000, text_raw="văn bản gốc còn nguyên")
        )
        db_session.commit()

    monkeypatch.setattr(meeting_finalization_service, "transcribe_ended_meeting", fake_full_file)

    def broken_curate(segments, **kwargs):
        raise TimeoutError("Modal cold start quá lâu")

    monkeypatch.setattr(meeting_finalization_service, "curate_segments_sync", broken_curate)

    # Không được raise ra ngoài — finalize_meeting_job phải hoàn tất bình thường.
    meeting_finalization_service.finalize_meeting_job(meeting_id)

    row = db_session.query(TranscriptSegment).filter_by(meeting_id=meeting_id).one()
    assert row.text_raw == "văn bản gốc còn nguyên"
    assert row.text_cleaned is None
    meeting = db_session.get(Meeting, meeting_id)
    assert meeting.progress_stage == "transcript_ready", "Curator lỗi không được biến finalize thành thất bại"
    assert meeting.progress_pct == 100


def test_end_meeting_does_not_auto_generate_summary(db_session, monkeypatch, tmp_path):
    """§20/§34.6 — End Meeting KHÔNG tự chạy Summary, chỉ Curator (cleanup, không phải LLM tóm tắt)."""
    user = User(email="no-auto-summary@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    recording = tmp_path / "mix.mp3"
    recording.write_bytes(b"audio")
    meeting = Meeting(
        host_id=user.id,
        title="No auto summary test",
        room_name=f"PHONG-{uuid.uuid4().hex}",
        status=MeetingStatus.ENDED,
        started_at=datetime.now(UTC),
        recording_object_key=str(recording),
    )
    db_session.add(meeting)
    db_session.commit()
    meeting_id = meeting.id

    monkeypatch.setattr(meeting_finalization_service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service, "meeting_has_stream_activity", lambda db, mid: False
    )
    monkeypatch.setattr(meeting_finalization_service, "transcribe_ended_meeting", lambda mid: None)
    monkeypatch.setattr(meeting_finalization_service, "curate_segments_sync", lambda segments, **kw: segments)

    import src.services.meeting_summary_service as summary_module

    summary_called = []
    monkeypatch.setattr(summary_module, "summarize_meeting", lambda *a, **kw: summary_called.append(1))
    monkeypatch.setattr(summary_module, "start_meeting_summary", lambda *a, **kw: summary_called.append(1))

    meeting_finalization_service.finalize_meeting_job(meeting_id)

    assert summary_called == [], "finalize_meeting_job không được gọi bất kỳ đường Summary nào"
    from src.db.models import SummaryItem

    assert db_session.query(SummaryItem).filter_by(meeting_id=meeting_id).count() == 0
