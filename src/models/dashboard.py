"""Schema cho Dashboard."""

import uuid
from datetime import datetime

from pydantic import BaseModel


class RecentAudioFile(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    file_size_bytes: int | None
    duration_sec: int | None
    created_at: datetime


class DashboardOverviewResponse(BaseModel):
    user_name: str
    total_files: int
    pending_files: int
    files_this_month: int
    storage_bytes: int
    recent_files: list[RecentAudioFile]
