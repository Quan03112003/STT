"""Public state for one cancellable AI operation run."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel


class OperationType(StrEnum):
    RETRANSCRIBE = "retranscribe"
    SUMMARY = "summary"


class OperationSourceType(StrEnum):
    AUDIO_JOB = "audio_job"
    MEETING = "meeting"


class OperationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELED = "canceled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class OperationStateResponse(BaseModel):
    run_id: uuid.UUID
    operation_type: OperationType
    source_type: OperationSourceType
    source_id: uuid.UUID
    status: OperationStatus
    rq_job_id: str | None = None
    modal_call_id: str | None = None
    progress_stage: str | None = None
    cancel_requested_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

