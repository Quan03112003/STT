"""API duyệt transcript + URL tải presigned — gắn vào router meeting_summary sẵn có."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from src.api.deps import CurrentUser, DbSession
from src.models.common import ErrorResponse
from src.security.recording_store import presigned_url, r2_key_mix, r2_key_speaker
from src.security.transcript_review import ReviewTranscriptRequest, ReviewTranscriptResponse, review_transcript


def bind_review_routes(router: APIRouter) -> None:
    @router.post(
        "/{meeting_id}/transcript/review",
        response_model=ReviewTranscriptResponse,
        summary="Host duyệt (và sửa) transcript trước khi tóm tắt",
        responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
    )
    def post_review_transcript(
        meeting_id: uuid.UUID,
        body: ReviewTranscriptRequest,
        db: DbSession,
        user: CurrentUser,
    ) -> ReviewTranscriptResponse:
        return review_transcript(db, user, meeting_id, body)

    @router.get(
        "/{meeting_id}/recording/presigned",
        summary="URL tải mix MP3 (R2, hết hạn). Fallback: path API cũ.",
        responses={404: {"model": ErrorResponse}},
    )
    def get_mix_presigned(meeting_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict:
        from src.services import meeting_service

        meeting_service.get_meeting(db, user, meeting_id)
        url = presigned_url(r2_key_mix(meeting_id))
        return {"url": url, "download_path": f"/api/v1/meetings/{meeting_id}/recording"}

    @router.get(
        "/{meeting_id}/speakers/{speaker_user_id}/audio/presigned",
        summary="URL tải MP3 từng người (R2). Fallback: path API cũ.",
        responses={404: {"model": ErrorResponse}},
    )
    def get_speaker_presigned(
        meeting_id: uuid.UUID,
        speaker_user_id: uuid.UUID,
        db: DbSession,
        user: CurrentUser,
    ) -> dict:
        from src.services import meeting_speaker_service

        meeting_speaker_service._require_member(db, user, meeting_id)
        url = presigned_url(r2_key_speaker(meeting_id, speaker_user_id))
        return {
            "url": url,
            "download_path": f"/api/v1/meetings/{meeting_id}/speakers/{speaker_user_id}/audio",
        }
