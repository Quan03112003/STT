import uuid
from datetime import UTC, datetime

from src.db.enums import MeetingStatus
from src.db.models import Meeting, TranscriptSegment, User
from src.services import meeting_end_transcription_service as service


def test_transcribe_ended_meeting_persists_batch_transcript(db_session, monkeypatch, tmp_path):
    user = User(email="host-stt@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    recording = tmp_path / "meeting.mp3"
    recording.write_bytes(b"audio")
    meeting = Meeting(
        host_id=user.id,
        title="Họp STT",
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
            end_ms=400,
            text_raw="live UX text",
        )
    )
    db_session.commit()

    monkeypatch.setattr(service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        service,
        "transcribe_file_modal",
        lambda _path, on_progress: (
            on_progress(55),
            ([type("Word", (), {"start": 0.0, "end": 1.2, "text": "Xin chào."})()], "Xin chào.", 1.2, {}),
        )[1],
    )

    service.transcribe_ended_meeting(meeting_id)

    segments = db_session.query(TranscriptSegment).filter_by(meeting_id=meeting_id).all()
    meeting = db_session.get(Meeting, meeting_id)
    assert [(s.start_ms, s.end_ms, s.text_raw) for s in segments] == [(0, 1200, "Xin chào.")]
    assert meeting.progress_stage == "Voice-to-text hoàn tất"
    assert meeting.progress_pct == 100
