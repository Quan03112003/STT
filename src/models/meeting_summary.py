"""DTO tóm tắt cuộc họp LiveKit — không đụng schema meeting.py cũ."""

import uuid
from typing import Any

from pydantic import BaseModel, Field

from src.models.operation import OperationStateResponse


class LiveMeetingSummaryResponse(BaseModel):
    meeting_id: uuid.UUID
    title: str
    status: str = Field(..., description="empty | ready | waiting_review | processing | done | error")
    is_host: bool = False
    segment_count: int = 0
    start_ms: int = 0
    end_ms: int = 0
    overview: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    highlights: list[dict[str, Any]] = Field(default_factory=list)
    facts: list[dict[str, Any]] = Field(default_factory=list)
    fact_warnings: list[str] = Field(default_factory=list)
    pipeline_error: str | None = None
    agent_timings_ms: dict[str, int] = Field(default_factory=dict)
    progress_stage: str | None = None
    progress_pct: int = Field(default=0, ge=0, le=100)
    active_operation: OperationStateResponse | None = None
