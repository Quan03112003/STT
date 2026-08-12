"""Mint LiveKit AccessToken cho phòng họp (SFU Cloud)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

from livekit.api import AccessToken, VideoGrants
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import BadRequestError, ForbiddenError
from src.db.enums import MeetingStatus
from src.db.models import User
from src.models.meeting import LiveKitTokenResponse
from src.services import meeting_service


def _require_configured() -> tuple[str, str, str]:
    settings = get_settings()
    url = (settings.livekit_url or "").strip()
    key = (settings.livekit_api_key or "").strip()
    secret = (settings.livekit_api_secret or "").strip()
    if not url or not key or not secret:
        raise BadRequestError(
            "Chưa cấu hình LiveKit. Thêm LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET vào .env",
            code="livekit_not_configured",
        )
    return url, key, secret


def create_meeting_token(db: Session, user: User, meeting_id: uuid.UUID) -> LiveKitTokenResponse:
    """Cấp JWT LiveKit: identity = user_id, room = meetings.room_name."""
    url, api_key, api_secret = _require_configured()
    meeting = meeting_service._load_meeting(db, meeting_id)

    is_host = meeting.host_id == user.id
    participant = next((p for p in meeting.participants if p.user_id == user.id), None)
    if participant is None and not is_host:
        raise ForbiddenError("Bạn không có quyền vào phòng LiveKit này")
    if meeting.status == MeetingStatus.ENDED:
        raise BadRequestError("Cuộc họp đã kết thúc")
    if (
        meeting.status == MeetingStatus.LIVE
        and participant is not None
        and participant.left_at is not None
        and not is_host
    ):
        raise ForbiddenError("Bạn đã rời phòng họp này")

    metadata = json.dumps(
        {
            "full_name": user.full_name,
            "is_host": is_host,
            "meeting_id": str(meeting.id),
        },
        ensure_ascii=False,
    )

    token = (
        AccessToken(api_key, api_secret)
        .with_identity(str(user.id))
        .with_name(user.full_name)
        .with_metadata(metadata)
        .with_ttl(timedelta(hours=6))
        .with_grants(
            VideoGrants(
                room_join=True,
                room=meeting.room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
                can_update_own_metadata=True,
            )
        )
        .to_jwt()
    )

    return LiveKitTokenResponse(
        token=token,
        url=url,
        room_name=meeting.room_name,
        identity=str(user.id),
    )
