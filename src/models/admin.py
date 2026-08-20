"""DTO cho toàn bộ khu vực quản trị hệ thống."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from src.db.enums import UserRole

# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

class AdminCreateUserRequest(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=255)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = UserRole.USER


class AdminUpdateUserStatusRequest(BaseModel):
    is_active: bool


class AdminUserResponse(BaseModel):
    id: uuid.UUID
    full_name: str
    email: EmailStr
    role: UserRole
    is_active: bool
    file_count: int
    created_at: datetime


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

class AdminFileResponse(BaseModel):
    id: uuid.UUID
    name: str
    owner: str
    owner_email: EmailStr
    file_type: str
    file_size_bytes: int | None
    duration_sec: int | None
    created_at: datetime
    status: str
    summary: str | None = None
    transcript: str | None = None
    error: str | None = None


# ---------------------------------------------------------------------------
# AI Monitor
# ---------------------------------------------------------------------------

class AdminJobResponse(BaseModel):
    id: uuid.UUID
    file_name: str
    step: str
    progress: int
    elapsed_sec: int
    status: str
    error: str | None = None
    progress_stt: int | None = None
    progress_diarize: int | None = None
    rq_job_id: str | None = None


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

class AdminUploadPoint(BaseModel):
    date: str
    count: int


class AdminRecentActivity(BaseModel):
    id: uuid.UUID
    file_name: str
    owner_email: EmailStr
    status: str
    created_at: datetime


class AdminDashboardResponse(BaseModel):
    total_users: int
    total_files: int
    processing_jobs: int
    total_storage_bytes: int
    success_jobs: int
    failed_jobs: int
    pending_jobs: int
    average_processing_sec: int
    uploads_7d: list[AdminUploadPoint]
    recent_activity: list[AdminRecentActivity]
