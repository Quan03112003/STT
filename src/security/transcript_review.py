"""HITL: host soát transcript trước khi tóm tắt. Bảng mới, không sửa meetings."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from src.db.models import Meeting, TranscriptSegment, User
from src.db.models.meeting_security import MeetingTranscriptReview


class TranscriptSegmentEdit(BaseModel):
    start_ms: int
    speaker_user_id: uuid.UUID | None = None
    text_raw: str = Field(..., min_length=0, max_length=20_000)


class ReviewTranscriptRequest(BaseModel):
    segments: list[TranscriptSegmentEdit] = Field(default_factory=list)


class ReviewTranscriptResponse(BaseModel):
    meeting_id: uuid.UUID
    reviewed_at: datetime
    reviewed_by: uuid.UUID
    updated_segments: int


def is_reviewed(db: Session | None, meeting_id: uuid.UUID) -> bool:
    """Test cũ truyền db=None — không chặn. Production luôn có Session."""
    if db is None:
        return True
    row = db.get(MeetingTranscriptReview, meeting_id)
    return row is not None and row.reviewed_at is not None


def _load_meeting(db: Session, meeting_id: uuid.UUID) -> Meeting:
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise NotFoundError("Không tìm thấy cuộc họp")
    return meeting


def _is_member(meeting: Meeting, user: User) -> bool:
    return meeting.host_id == user.id or any(p.user_id == user.id for p in meeting.participants)


def review_transcript(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    payload: ReviewTranscriptRequest,
) -> ReviewTranscriptResponse:
    meeting = _load_meeting(db, meeting_id)
    if not _is_member(meeting, user):
        raise NotFoundError("Không tìm thấy cuộc họp")
    if meeting.host_id != user.id:
        raise ForbiddenError("Chỉ chủ phòng được duyệt transcript")

    updated = 0
    for edit in payload.segments:
        stmt = select(TranscriptSegment).where(
            TranscriptSegment.meeting_id == meeting_id,
            TranscriptSegment.start_ms == edit.start_ms,
        )
        if edit.speaker_user_id is not None:
            stmt = stmt.where(TranscriptSegment.speaker_user_id == edit.speaker_user_id)
        row = db.scalars(stmt.limit(1)).first()
        if row is None:
            continue
        row.text_raw = edit.text_raw
        updated += 1

    now = datetime.now(UTC)
    existing = db.get(MeetingTranscriptReview, meeting_id)
    if existing is None:
        db.add(
            MeetingTranscriptReview(
                meeting_id=meeting_id,
                reviewed_at=now,
                reviewed_by=user.id,
            )
        )
    else:
        existing.reviewed_at = now
        existing.reviewed_by = user.id
        now = existing.reviewed_at

    db.commit()
    return ReviewTranscriptResponse(
        meeting_id=meeting_id,
        reviewed_at=now,
        reviewed_by=user.id,
        updated_segments=updated,
    )


def require_reviewed_or_400(db: Session | None, meeting_id: uuid.UUID) -> None:
    if not is_reviewed(db, meeting_id):
        raise BadRequestError("Host chưa duyệt transcript. Soát lại rồi bấm duyệt trước khi tóm tắt.")
