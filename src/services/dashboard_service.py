"""Business logic cho User Dashboard."""

import uuid
from datetime import UTC, datetime
from pathlib import PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.db.enums import AudioJobStatus
from src.db.models import AudioJob, User
from src.models.dashboard import (
    DashboardOverviewResponse,
    RecentAudioFile,
)

RECENT_FILE_LIMIT = 5


def _get_file_name(object_key: str) -> str:
    """Lấy tên file cuối cùng từ R2 object key.

    Ví dụ:
    audio/user/job/test.mp3
    -> test.mp3
    """
    if not object_key:
        return "file"

    return PurePosixPath(
        object_key
    ).name or "file"


def get_dashboard_overview(
    db: Session,
    user: User,
) -> DashboardOverviewResponse:
    """Lấy dữ liệu dashboard thật của user."""

    user_id: uuid.UUID = user.id

    # -----------------------------
    # Tổng số file đã upload
    # -----------------------------
    total_files = (
        db.scalar(
            select(
                func.count(AudioJob.id)
            ).where(
                AudioJob.user_id == user_id
            )
        )
        or 0
    )

    # -----------------------------
    # File đang chờ AI xử lý
    # -----------------------------
    pending_files = (
        db.scalar(
            select(
                func.count(AudioJob.id)
            ).where(
                AudioJob.user_id == user_id,
                AudioJob.status
                == AudioJobStatus.PENDING,
            )
        )
        or 0
    )

    # -----------------------------
    # Tổng dung lượng đã sử dụng
    # -----------------------------
    storage_bytes = (
        db.scalar(
            select(
                func.coalesce(
                    func.sum(
                        AudioJob.file_size_bytes
                    ),
                    0,
                )
            ).where(
                AudioJob.user_id == user_id
            )
        )
        or 0
    )

    storage_bytes = int(
        storage_bytes
    )

    # -----------------------------
    # File upload trong tháng này
    #
    # Dữ liệu created_at trong project
    # được lưu timezone-aware.
    # -----------------------------
    now = datetime.now(UTC)

    month_start = datetime(
        year=now.year,
        month=now.month,
        day=1,
        tzinfo=UTC,
    )

    if now.month == 12:
        next_month_start = datetime(
            year=now.year + 1,
            month=1,
            day=1,
            tzinfo=UTC,
        )
    else:
        next_month_start = datetime(
            year=now.year,
            month=now.month + 1,
            day=1,
            tzinfo=UTC,
        )

    files_this_month = (
        db.scalar(
            select(
                func.count(AudioJob.id)
            ).where(
                AudioJob.user_id == user_id,
                AudioJob.created_at
                >= month_start,
                AudioJob.created_at
                < next_month_start,
            )
        )
        or 0
    )

    # -----------------------------
    # 5 file gần nhất
    # -----------------------------
    recent_jobs = (
        db.scalars(
            select(AudioJob)
            .where(
                AudioJob.user_id
                == user_id
            )
            .order_by(
                AudioJob.created_at.desc()
            )
            .limit(
                RECENT_FILE_LIMIT
            )
        )
        .all()
    )

    recent_files = [
        RecentAudioFile(
            id=job.id,
            title=job.title,
            file_name=_get_file_name(
                job.source_object_key
            ),
            status=job.status,
            file_size_bytes=(
                job.file_size_bytes
                or 0
            ),
            duration_sec=job.duration_sec,
            created_at=job.created_at,
        )
        for job in recent_jobs
    ]

    return DashboardOverviewResponse(
        user_name=(
            user.full_name
            or user.email
            or "Người dùng"
        ),
        total_files=int(
            total_files
        ),
        pending_files=int(
            pending_files
        ),
        files_this_month=int(
            files_this_month
        ),
        storage_bytes=storage_bytes,
        recent_files=recent_files,
    )
