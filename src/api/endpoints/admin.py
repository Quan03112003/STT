"""Endpoints quản trị hệ thống → `/api/v1/admin`."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from src.api.deps import AdminUser, DbSession
from src.models.admin import (
    AdminCreateUserRequest,
    AdminDashboardResponse,
    AdminFileResponse,
    AdminJobResponse,
    AdminUpdateUserStatusRequest,
    AdminUserActivityResponse,
    AdminUserResponse,
)
from src.services import admin_service

router = APIRouter(prefix="/admin", tags=["Admin"])


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@router.get(
    "/dashboard",
    response_model=AdminDashboardResponse,
    summary="Số liệu thật cho Admin Dashboard",
)
def dashboard(
    db: DbSession,
    _admin: AdminUser,
) -> AdminDashboardResponse:
    return admin_service.get_dashboard(db)


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

@router.get(
    "/users",
    response_model=list[AdminUserResponse],
)
def list_users(
    db: DbSession,
    _admin: AdminUser,
) -> list[AdminUserResponse]:
    return admin_service.list_users(db)


@router.get(
    "/users/{user_id}/activity",
    response_model=AdminUserActivityResponse,
    summary="Thống kê hoạt động chi tiết của một tài khoản",
)
def get_user_activity(
    user_id: uuid.UUID,
    db: DbSession,
    _admin: AdminUser,
) -> AdminUserActivityResponse:
    return admin_service.get_user_activity(db, user_id)


@router.post(
    "/users",
    response_model=AdminUserResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_user(
    payload: AdminCreateUserRequest,
    db: DbSession,
    _admin: AdminUser,
) -> AdminUserResponse:
    return admin_service.create_user(
        db,
        full_name=payload.full_name,
        email=str(payload.email),
        password=payload.password,
        role=payload.role,
    )


@router.patch(
    "/users/{user_id}/status",
    response_model=AdminUserResponse,
)
def update_user_status(
    user_id: uuid.UUID,
    payload: AdminUpdateUserStatusRequest,
    db: DbSession,
    admin: AdminUser,
) -> AdminUserResponse:
    return admin_service.update_user_status(
        db,
        admin_id=admin.id,
        user_id=user_id,
        is_active=payload.is_active,
    )


@router.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_user(
    user_id: uuid.UUID,
    db: DbSession,
    admin: AdminUser,
) -> None:
    admin_service.delete_user(
        db,
        admin_id=admin.id,
        user_id=user_id,
    )


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

@router.get(
    "/files",
    response_model=list[AdminFileResponse],
    summary="Danh sách file upload thật của toàn hệ thống",
)
def list_files(
    db: DbSession,
    _admin: AdminUser,
) -> list[AdminFileResponse]:
    return admin_service.list_files(db)


@router.delete(
    "/files/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Admin xóa file/audio job",
)
def delete_file(
    job_id: uuid.UUID,
    db: DbSession,
    _admin: AdminUser,
) -> None:
    admin_service.delete_file(db, job_id)


# ---------------------------------------------------------------------------
# AI Monitor
# ---------------------------------------------------------------------------

@router.get(
    "/jobs",
    response_model=list[AdminJobResponse],
    summary="Trạng thái RQ/STT/diarization thật",
)
def list_jobs(
    db: DbSession,
    _admin: AdminUser,
) -> list[AdminJobResponse]:
    return admin_service.list_jobs(db)


@router.post(
    "/jobs/{job_id}/retry",
    status_code=status.HTTP_204_NO_CONTENT,
)
def retry_job(
    job_id: uuid.UUID,
    db: DbSession,
    _admin: AdminUser,
) -> None:
    admin_service.retry_job(db, job_id)


@router.post(
    "/jobs/{job_id}/cancel",
    status_code=status.HTTP_204_NO_CONTENT,
)
def cancel_job(
    job_id: uuid.UUID,
    db: DbSession,
    _admin: AdminUser,
) -> None:
    admin_service.cancel_job(db, job_id)
