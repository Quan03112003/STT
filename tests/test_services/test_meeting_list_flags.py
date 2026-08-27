from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import event

from src.db.enums import MeetingStatus, UserRole
from src.db.models import Meeting, SummaryItem, TranscriptSegment, User
from src.services import meeting_service


def _user(db, email: str = "meeting-list@example.com") -> User:
    user = User(email=email, full_name="Meeting List", role=UserRole.USER, is_active=True)
    db.add(user)
    db.flush()
    return user


def _meeting(
    db,
    host: User,
    *,
    title: str,
    created_at: datetime | None = None,
    started_at: datetime | None = None,
    recording_object_key: str | None = None,
) -> Meeting:
    meeting = Meeting(
        host_id=host.id,
        title=title,
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
        created_at=created_at or datetime(2026, 8, 17, 8, 0),
        started_at=started_at,
        recording_object_key=recording_object_key,
    )
    db.add(meeting)
    db.flush()
    return meeting


def _add_transcript(db, meeting: Meeting) -> None:
    db.add(
        TranscriptSegment(
            meeting_id=meeting.id,
            start_ms=0,
            end_ms=1000,
            text_raw="Nội dung cuộc họp",
        )
    )


def _add_summary(db, meeting: Meeting) -> None:
    db.add(
        SummaryItem(
            meeting_id=meeting.id,
            order_index=0,
            topic="Kết luận",
            content="Đã thống nhất",
            confidence=1.0,
        )
    )


def test_list_my_meetings_tra_dung_flags_va_created_at(db_session):
    host = _user(db_session)
    created_at = datetime(2026, 8, 10, 7, 30)
    started_at = created_at + timedelta(days=5, hours=2)
    empty = _meeting(db_session, host, title="Chưa có transcript")
    transcript_only = _meeting(db_session, host, title="Chỉ có transcript")
    complete = _meeting(
        db_session,
        host,
        title="Đã tóm tắt",
        created_at=created_at,
        started_at=started_at,
    )
    _add_transcript(db_session, transcript_only)
    _add_transcript(db_session, complete)
    _add_summary(db_session, complete)
    db_session.commit()

    by_id = {item.id: item for item in meeting_service.list_my_meetings(db_session, host)}

    assert (by_id[empty.id].has_transcript, by_id[empty.id].has_summary) == (False, False)
    assert (by_id[transcript_only.id].has_transcript, by_id[transcript_only.id].has_summary) == (True, False)
    assert (by_id[complete.id].has_transcript, by_id[complete.id].has_summary) == (True, True)
    assert by_id[empty.id].processing_status == "processing"
    assert by_id[transcript_only.id].processing_status == "transcript_ready"
    assert by_id[complete.id].processing_status == "ready"
    assert by_id[complete.id].created_at == created_at
    assert by_id[complete.id].started_at == started_at
    assert by_id[complete.id].created_at != by_id[complete.id].started_at


def test_list_my_meetings_khong_n_plus_one(db_session):
    host = _user(db_session, "meeting-query-count@example.com")
    _meeting(db_session, host, title="Một")
    db_session.commit()
    engine = db_session.get_bind()

    def count_queries() -> int:
        count = 0

        def before_cursor_execute(*_args) -> None:
            nonlocal count
            count += 1

        event.listen(engine, "before_cursor_execute", before_cursor_execute)
        try:
            meeting_service.list_my_meetings(db_session, host)
        finally:
            event.remove(engine, "before_cursor_execute", before_cursor_execute)
        return count

    one_meeting_queries = count_queries()
    _meeting(db_session, host, title="Hai")
    third = _meeting(db_session, host, title="Ba")
    _add_transcript(db_session, third)
    _add_summary(db_session, third)
    db_session.commit()

    three_meeting_queries = count_queries()

    assert three_meeting_queries == one_meeting_queries


def test_delete_recording_tra_dung_flags_va_is_host(db_session, tmp_path):
    host = _user(db_session, "meeting-delete@example.com")
    recording = tmp_path / "meeting.mp3"
    recording.write_bytes(b"mp3")
    meeting = _meeting(
        db_session,
        host,
        title="Xóa ghi âm",
        recording_object_key=str(recording),
    )
    _add_transcript(db_session, meeting)
    _add_summary(db_session, meeting)
    db_session.commit()

    response = meeting_service.delete_recording(db_session, host, meeting.id)

    assert response.is_host is True
    assert response.has_transcript is True
    assert response.has_summary is True
    assert response.created_at == meeting.created_at
    assert not recording.exists()
