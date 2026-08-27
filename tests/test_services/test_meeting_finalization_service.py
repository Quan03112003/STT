from __future__ import annotations

import uuid
from datetime import UTC, datetime

from src.db.enums import MeetingStatus
from src.db.models import Meeting, TranscriptSegment, User
from src.services import meeting_finalization_service


def test_finalize_job_prefers_drained_stream_transcript(db_session, monkeypatch, tmp_path):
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

    monkeypatch.setattr(meeting_finalization_service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service,
        "meeting_has_stream_activity",
        lambda db, mid: True,
    )

    def fake_barrier(db, mid):
        db.add(TranscriptSegment(meeting_id=mid, start_ms=0, end_ms=1000, text_raw="Xin chào"))
        db.commit()
        return {"committed_segments": 1}

    monkeypatch.setattr(
        meeting_finalization_service.meeting_stream_service,
        "finalize_meeting_stream_barrier",
        fake_barrier,
    )
    batch_called = []
    monkeypatch.setattr(
        meeting_finalization_service,
        "transcribe_ended_meeting",
        lambda mid: batch_called.append(mid),
    )

    meeting_finalization_service.finalize_meeting_job(meeting_id)

    assert batch_called == []
    meeting = db_session.get(Meeting, meeting_id)
    assert meeting.progress_stage == "transcript_ready"
    assert meeting.progress_pct == 100
