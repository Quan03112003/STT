"""Endpoints domain fact → `/api/v1/facts` — duyệt Human-in-the-loop (docs/architecture/18 §1.6)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from src.api.deps import CurrentUser, DbSession
from src.models.fact import FactResponse, FactUpdateRequest
from src.services.fact_service import FactReviewService

router = APIRouter(prefix="/facts", tags=["Facts"])


@router.patch(
    "/{fact_id}",
    response_model=FactResponse,
    summary="Duyệt một fact đang chờ xác nhận (needs_review=True)",
)
def duyet_fact(
    db: DbSession,
    user: CurrentUser,
    fact_id: uuid.UUID,
    body: FactUpdateRequest,
) -> FactResponse:
    service = FactReviewService(db)
    fact = service.lay_fact_cua_toi(user.id, fact_id)
    fact_da_duyet = service.duyet(
        fact,
        content=body.content,
        due_date=body.due_date,
        needs_review=body.needs_review,
    )
    return FactResponse.model_validate(fact_da_duyet)
