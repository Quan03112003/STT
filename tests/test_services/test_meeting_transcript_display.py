from __future__ import annotations

import uuid

from src.db.enums import MeetingStatus, UserRole
from src.db.models import Meeting, TranscriptSegment, User
from src.services import meeting_transcript_service


def test_transcript_speaker_exposes_deterministic_display_metadata(db_session):
    host = User(
        email="hung-transcript@example.com",
        full_name="Nguyễn Xuân Hùng",
        avatar_url="https://example.test/avatar.png",
        role=UserRole.USER,
        is_active=True,
    )
    db_session.add(host)
    db_session.flush()
    meeting = Meeting(
        host_id=host.id,
        title="Họp sản phẩm",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db_session.add(meeting)
    db_session.commit()

    transcript = meeting_transcript_service.get_meeting_transcript(db_session, host, meeting.id)

    assert len(transcript.speakers) == 1
    speaker = transcript.speakers[0]
    assert speaker.speaker_user_id == host.id
    assert speaker.display_name == "Nguyễn Xuân Hùng"
    assert speaker.avatar_url == "https://example.test/avatar.png"
    assert speaker.speaker_label == "Host - Nguyễn Xuân Hùng"


def test_transcript_exposes_canonical_word_confidence_without_migration(db_session):
    host = User(
        email="word-review@example.com",
        full_name="Người kiểm duyệt",
        role=UserRole.USER,
        is_active=True,
    )
    db_session.add(host)
    db_session.flush()
    meeting = Meeting(
        host_id=host.id,
        title="Họp có confidence",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
        recording_object_key="/tmp/canonical-meeting.mp3",
    )
    db_session.add(meeting)
    db_session.flush()
    db_session.add(
        TranscriptSegment(
            meeting_id=meeting.id,
            start_ms=1000,
            end_ms=1700,
            text_raw="hiệu năng",
            confidence=0.21,
            needs_review=True,
            words=[
                {"text": "hiệu", "start_ms": 1000, "end_ms": 1300, "p": 0.91},
                {"text": "năng", "start_ms": 1300, "end_ms": 1700, "p": 0.21},
            ],
        )
    )
    db_session.commit()

    transcript = meeting_transcript_service.get_meeting_transcript(db_session, host, meeting.id)

    segment = transcript.blocks[0].segments[0]
    assert transcript.confidence_threshold == 0.55
    assert transcript.recording_url == f"/api/v1/meetings/{meeting.id}/recording"
    assert segment.confidence == 0.21
    assert segment.needs_review is True
    assert segment.words is not None
    assert segment.words[1].text == "năng"
    assert segment.words[1].p == 0.21
