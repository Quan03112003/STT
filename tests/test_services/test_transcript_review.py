"""HITL transcript: chưa duyệt thì không tóm tắt; user khác không duyệt được."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.core.exceptions import NotFoundError
from src.db.enums import MeetingStatus, UserRole
from src.db.models import Meeting, MeetingParticipant, TranscriptSegment, User
from src.models.operation import (
    OperationSourceType,
    OperationStateResponse,
    OperationStatus,
    OperationType,
)
from src.security.install import install_security_hooks
from src.security.transcript_review import (
    ReviewTranscriptRequest,
    TranscriptSegmentEdit,
    is_reviewed,
    review_transcript,
)
from src.services import meeting_service, meeting_summary_service


def _user(db, email: str) -> User:
    user = User(email=email, full_name=email.split("@")[0], role=UserRole.USER, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _meeting(db, host: User) -> Meeting:
    meeting = Meeting(
        host_id=host.id,
        title="Họp bảo mật",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db.add(meeting)
    db.commit()
    db.refresh(meeting)
    return meeting


def test_chua_duyet_van_tom_tat_duoc(db_session, monkeypatch, tmp_path):
    """Soát transcript là TỰ CHỌN: chưa duyệt vẫn phải tóm tắt được.

    Trước đây trạng thái trả về là `waiting_review` và nút tóm tắt bị khoá. Test này khoá
    lại quy tắc mới để không ai vô tình dựng lại cổng chặn qua `install_security_hooks`."""
    install_security_hooks()
    host = _user(db_session, "host-hitl@example.com")
    meeting = _meeting(db_session, host)
    db_session.add(
        TranscriptSegment(
            meeting_id=meeting.id,
            start_ms=0,
            end_ms=1000,
            text_raw="Nam chốt hạn 50 triệu",
        )
    )
    db_session.commit()

    monkeypatch.setattr(meeting_summary_service, "SUMMARY_ROOT", tmp_path)
    monkeypatch.setattr(meeting_summary_service.meeting_service, "_load_meeting", lambda db, mid: meeting)
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_require_meeting_member",
        lambda m, u: None,
    )
    monkeypatch.setattr(
        meeting_summary_service.meeting_transcript_service,
        "_load_segments",
        lambda db, mid: db_session.query(TranscriptSegment).filter_by(meeting_id=meeting.id).all(),
    )
    run_id = uuid.uuid4()
    active = OperationStateResponse(
        run_id=run_id,
        operation_type=OperationType.SUMMARY,
        source_type=OperationSourceType.MEETING,
        source_id=meeting.id,
        status=OperationStatus.QUEUED,
        progress_stage="Đang chờ trong hàng đợi tóm tắt",
    )
    reads = 0

    def current_operation(*args):
        nonlocal reads
        reads += 1
        return None if reads <= 2 else active

    monkeypatch.setattr(meeting_summary_service.operation_service, "get_current_operation", current_operation)
    monkeypatch.setattr(
        meeting_summary_service.operation_service,
        "create_operation",
        lambda **kwargs: active,
    )
    monkeypatch.setattr(meeting_summary_service.operation_service, "attach_rq_job", lambda *args: None)
    monkeypatch.setattr(meeting_summary_service.operation_service, "check_active", lambda *args: active)
    monkeypatch.setattr(meeting_summary_service.operation_service, "set_progress", lambda *args: None)
    monkeypatch.setattr(
        meeting_summary_service,
        "get_queue",
        lambda: SimpleNamespace(
            enqueue=lambda *args, **kwargs: SimpleNamespace(id="rq-review-summary")
        ),
    )

    out = meeting_summary_service.get_meeting_summary(db_session, host, meeting.id)
    assert out.status == "ready"
    assert out.is_host is True

    started = meeting_summary_service.start_meeting_summary(db_session, host, meeting.id)
    assert started.status == "processing"
    # Vẫn chưa duyệt — trạng thái duyệt được LƯU cho audit/UI, nhưng không gác cửa tóm tắt.
    assert is_reviewed(db_session, meeting.id) is False


def test_list_my_meetings_phan_biet_host_va_participant(db_session):
    host = _user(db_session, "host-list@example.com")
    participant = _user(db_session, "participant-list@example.com")
    meeting = _meeting(db_session, host)
    db_session.add(
        MeetingParticipant(
            meeting_id=meeting.id,
            person_id=uuid.uuid4(),
            user_id=participant.id,
            joined_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    host_item = meeting_service.list_my_meetings(db_session, host)[0]
    participant_item = meeting_service.list_my_meetings(db_session, participant)[0]

    assert host_item.id == meeting.id
    assert host_item.is_host is True
    assert participant_item.id == meeting.id
    assert participant_item.is_host is False


def test_host_duyet_va_sua_text(db_session):
    host = _user(db_session, "host-duyet@example.com")
    meeting = _meeting(db_session, host)
    db_session.add(
        TranscriptSegment(
            meeting_id=meeting.id,
            start_ms=0,
            end_ms=2000,
            text_raw="500 triệu",
            speaker_user_id=host.id,
        )
    )
    db_session.commit()

    out = review_transcript(
        db_session,
        host,
        meeting.id,
        ReviewTranscriptRequest(
            segments=[TranscriptSegmentEdit(start_ms=0, speaker_user_id=host.id, text_raw="50 triệu")]
        ),
    )
    assert out.updated_segments == 1
    assert is_reviewed(db_session, meeting.id) is True
    row = db_session.query(TranscriptSegment).filter_by(meeting_id=meeting.id).one()
    assert row.text_raw == "50 triệu"


def test_user_khac_khong_duyet_duoc(db_session):
    host = _user(db_session, "host-acl@example.com")
    other = _user(db_session, "khach-acl@example.com")
    meeting = _meeting(db_session, host)

    with pytest.raises(NotFoundError):
        review_transcript(db_session, other, meeting.id, ReviewTranscriptRequest())
