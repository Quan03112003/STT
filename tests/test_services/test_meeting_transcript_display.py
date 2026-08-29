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


def test_meeting_transcript_phoi_bay_du_thong_tin_de_to_mau(db_session):
    """Màn duyệt cuộc họp phải nhận ĐỦ dữ liệu để tô NORMAL/RED/YELLOW như màn file MP3.

    Thiếu bất kỳ trường nào ở đây là FE phải tự nghĩ ra luật màu thứ hai — và hai màn duyệt
    sẽ tô khác nhau cho cùng một đoạn.
    """
    host = User(
        email="meeting-yellow@example.com",
        full_name="Người duyệt họp",
        role=UserRole.USER,
        is_active=True,
    )
    db_session.add(host)
    db_session.flush()
    meeting = Meeting(
        host_id=host.id,
        title="Họp có Curator",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
        recording_object_key="meetings/rec.mp3",
    )
    db_session.add(meeting)
    db_session.flush()
    db_session.add(
        TranscriptSegment(
            meeting_id=meeting.id,
            start_ms=12100,
            end_ms=13000,
            text_raw="em đang dùng me mô ri",
            text_cleaned="em đang dùng memory",
            text_cleaned_by="curator",
            confidence=0.22,
            needs_review=True,
            words=[
                {"text": "em", "start_ms": 12100, "end_ms": 12150, "p": 0.95},
                {"text": "đang", "start_ms": 12150, "end_ms": 12200, "p": 0.93},
                {"text": "dùng", "start_ms": 12200, "end_ms": 12250, "p": 0.91},
                {"text": "me", "start_ms": 12250, "end_ms": 12400, "p": 0.31},
                {"text": "mô", "start_ms": 12400, "end_ms": 12600, "p": 0.22},
                {"text": "ri", "start_ms": 12600, "end_ms": 13000, "p": 0.44},
            ],
        )
    )
    db_session.commit()

    transcript = meeting_transcript_service.get_meeting_transcript(db_session, host, meeting.id)
    segment = transcript.blocks[0].segments[0]

    assert transcript.recording_url is not None, "phải có nguồn audio để bấm-nghe"
    assert segment.text_cleaned_by == "curator"
    assert segment.curator_called is True
    sua = [s for s in segment.curator_spans if s.status == "curator_corrected"]
    assert [s.text for s in sua] == ["memory"]
    assert sua[0].raw_text == "me mô ri"
    assert (sua[0].start_ms, sua[0].end_ms) == (12250, 13000), "hợp mốc của 'me mô ri'"


def test_meeting_ban_nguoi_dung_sua_khong_thanh_mau_vang(db_session):
    host = User(
        email="meeting-human@example.com", full_name="Thư ký", role=UserRole.USER, is_active=True
    )
    db_session.add(host)
    db_session.flush()
    meeting = Meeting(
        host_id=host.id,
        title="Họp sửa tay",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db_session.add(meeting)
    db_session.flush()
    db_session.add(
        TranscriptSegment(
            meeting_id=meeting.id,
            start_ms=0,
            end_ms=900,
            text_raw="me mô ri",
            text_cleaned="bộ nhớ",
            text_cleaned_by="human",
        )
    )
    db_session.commit()

    segment = meeting_transcript_service.get_meeting_transcript(
        db_session, host, meeting.id
    ).blocks[0].segments[0]

    assert segment.curator_spans is None
    assert segment.curator_called is False
