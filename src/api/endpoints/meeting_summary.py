"""API tóm tắt cuộc họp LiveKit → `/api/v1/meetings/{id}/summary`."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from src.api.deps import CurrentUser, DbSession
from src.models.common import ErrorResponse
from src.models.meeting_summary import LiveMeetingSummaryResponse
from src.services import meeting_summary_service

router = APIRouter(prefix="/meetings", tags=["Meeting Summary"])


@router.get(
    "/{meeting_id}/summary",
    response_model=LiveMeetingSummaryResponse,
    summary="Lấy bản tóm tắt cuộc họp (nếu đã chạy pipeline)",
    responses={404: {"model": ErrorResponse}},
)
def get_meeting_summary(
    meeting_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> LiveMeetingSummaryResponse:
    return meeting_summary_service.get_meeting_summary(db, user, meeting_id)


@router.post(
    "/{meeting_id}/summary",
    response_model=LiveMeetingSummaryResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Xếp hàng tóm tắt (ghép start_ms → multi-agent). Poll GET để lấy %.",
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def run_meeting_summary(
    meeting_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> LiveMeetingSummaryResponse:
    return meeting_summary_service.start_meeting_summary(db, user, meeting_id)


# Phải nằm CUỐI FILE: lớp bảo mật PLO6 vá (monkeypatch) các route/service đã khai báo
# ở trên. Gọi sớm hơn thì chưa có gì để vá.
from src.security.install import install_security_hooks  # noqa: E402

install_security_hooks(router)
