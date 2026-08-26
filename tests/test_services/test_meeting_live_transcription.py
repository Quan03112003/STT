import uuid
from datetime import UTC, datetime

import numpy as np

from src.db.enums import MeetingStatus
from src.db.models import Meeting, TranscriptSegment, User
from src.services import meeting_live_transcription_service as service


def test_live_pcm_replaces_same_sequence_and_keeps_timeline(db_session, monkeypatch):
    user = User(email="live-stt@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Họp trực tiếp",
        room_name=f"LIVE-{uuid.uuid4().hex}",
        status=MeetingStatus.LIVE,
        started_at=datetime.now(UTC),
    )
    db_session.add(meeting)
    db_session.commit()
    monkeypatch.setattr(
        service,
        "transcribe_file_modal",
        lambda _path, **_kwargs: ([type("Word", (), {"start": 0.2, "end": 1.1, "text": "Xin chào"})()], "Xin chào", 1.1, {}),
    )
    pcm = np.zeros(16_000, dtype=np.float32).tobytes()

    assert service.transcribe_pcm_window(
        db_session, user, meeting.id, sequence=3, start_ms=10_000, sample_rate=16_000, pcm_bytes=pcm
    ) == 1
    # Retry cùng sequence phải thay thế, không nhân đôi transcript.
    assert service.transcribe_pcm_window(
        db_session, user, meeting.id, sequence=3, start_ms=10_000, sample_rate=16_000, pcm_bytes=pcm
    ) == 1

    rows = db_session.query(TranscriptSegment).filter_by(meeting_id=meeting.id).all()
    assert [(row.chunk_index, row.start_ms, row.end_ms, row.text_raw) for row in rows] == [
        (3, 10_200, 11_100, "Xin chào")
    ]
