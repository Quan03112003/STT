"""Endpoints domain person → `/api/v1/persons` — gộp thủ công 2 person trùng (voiceprint)."""

from __future__ import annotations

from fastapi import APIRouter

from src.api.deps import CurrentUser, DbSession
from src.models.person import PersonMergeRequest, PersonResponse
from src.services.voiceprint_service import PersonMergeService

router = APIRouter(prefix="/persons", tags=["Persons"])


@router.post(
    "/merge",
    response_model=PersonResponse,
    summary="Gộp 2 person trùng (lưới an toàn khi voiceprint không tự nhận ra)",
)
def gop_person(db: DbSession, user: CurrentUser, body: PersonMergeRequest) -> PersonResponse:
    service = PersonMergeService(db)
    person_da_gop = service.gop(user.id, body.primary_person_id, body.duplicate_person_id)
    return PersonResponse.model_validate(person_da_gop)
