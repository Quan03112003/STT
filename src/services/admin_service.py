"""Business logic cho Admin Dashboard, Users, Files và AI Monitor."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from redis.exceptions import RedisError
from rq import Retry
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import (
    BadRequestError,
    ConflictError,
    ExternalServiceError,
    NotFoundError,
)
from src.core.security import hash_password
from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, TranscriptSegment, User
from src.models.admin import (
    AdminDashboardResponse,
    AdminFileResponse,
    AdminJobResponse,
    AdminRecentActivity,
    AdminUploadPoint,
    AdminUserResponse,
)
from src.queue import get_queue
from src.services import auth_service, voice_service
from src.services.audio_pipeline_service import summarize_job, transcribe_job

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CANCEL_MARKER = "[admin-cancelled]"


def _ui_status(job: AudioJob) -> str:
    """Map status DB sang status UI Admin."""
    if job.error_message and job.error_message.startswith(_CANCEL_MARKER):
        return "cancelled"
    if job.status == AudioJobStatus.DONE:
        return "success"
    if job.status == AudioJobStatus.ERROR:
        return "failed"
    return "processing"


def _file_type(object_key: str) -> str:
    suffix = Path(object_key).suffix.lower()
    return "Video" if suffix in {".mp4", ".mov", ".mkv", ".webm"} else "Audio"


def _file_name(job: AudioJob) -> str:
    # source_object_key giữ tên file gốc ở cuối key; fallback về title nếu key lạ.
    name = Path(job.source_object_key).name
    return name or job.title


def _elapsed_sec(job: AudioJob) -> int:
    start = job.created_at
    end = job.completed_at or datetime.now(UTC)

    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)

    return max(0, int((end - start).total_seconds()))


def _progress(job: AudioJob) -> int:
    if job.status == AudioJobStatus.DONE:
        return 100

    values = [
        value
        for value in (job.progress_stt, job.progress_diarize)
        if value is not None
    ]

    if values:
        # STT Modal có thể xong rất nhanh nhưng diarization CPU còn chạy.
        # Dùng min để thanh không nhảy lên gần 100% rồi đứng im.
        return max(0, min(99, min(values)))

    if job.status == AudioJobStatus.PROCESSING:
        return 5 if job.progress_stage else 1

    return 0


def _step(job: AudioJob) -> str:
    if job.error_message and job.error_message.startswith(_CANCEL_MARKER):
        return "Đã hủy bởi quản trị viên"
    if job.status == AudioJobStatus.DONE:
        return "Hoàn thành"
    if job.status == AudioJobStatus.ERROR:
        return "Thất bại"
    if job.status == AudioJobStatus.PENDING:
        return "Đang chờ xử lý"
    return job.progress_stage or "Đang xử lý"


def _to_user_response(user: User, file_count: int = 0) -> AdminUserResponse:
    return AdminUserResponse(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        file_count=file_count,
        created_at=user.created_at,
    )


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

def get_dashboard(db: Session) -> AdminDashboardResponse:
    total_users = int(db.scalar(select(func.count(User.id))) or 0)
    total_files = int(db.scalar(select(func.count(AudioJob.id))) or 0)

    processing_jobs = int(
        db.scalar(
            select(func.count(AudioJob.id)).where(
                AudioJob.status == AudioJobStatus.PROCESSING
            )
        )
        or 0
    )
    success_jobs = int(
        db.scalar(
            select(func.count(AudioJob.id)).where(
                AudioJob.status == AudioJobStatus.DONE
            )
        )
        or 0
    )
    failed_jobs = int(
        db.scalar(
            select(func.count(AudioJob.id)).where(
                AudioJob.status == AudioJobStatus.ERROR
            )
        )
        or 0
    )
    pending_jobs = int(
        db.scalar(
            select(func.count(AudioJob.id)).where(
                AudioJob.status == AudioJobStatus.PENDING
            )
        )
        or 0
    )
    total_storage_bytes = int(
        db.scalar(select(func.coalesce(func.sum(AudioJob.file_size_bytes), 0)))
        or 0
    )

    done_jobs = list(
        db.scalars(
            select(AudioJob).where(
                AudioJob.status == AudioJobStatus.DONE,
                AudioJob.completed_at.is_not(None),
            )
        ).all()
    )
    if done_jobs:
        average_processing_sec = int(
            sum(_elapsed_sec(job) for job in done_jobs) / len(done_jobs)
        )
    else:
        average_processing_sec = 0

    today = datetime.now(UTC).date()
    first_day = today - timedelta(days=6)
    start_dt = datetime.combine(first_day, datetime.min.time(), tzinfo=UTC)

    recent_upload_dates = db.scalars(
        select(AudioJob.created_at).where(AudioJob.created_at >= start_dt)
    ).all()
    counts_by_date: dict[date, int] = defaultdict(int)
    for created_at in recent_upload_dates:
        value = created_at
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        counts_by_date[value.date()] += 1

    uploads_7d = [
        AdminUploadPoint(
            date=(first_day + timedelta(days=i)).isoformat(),
            count=counts_by_date[first_day + timedelta(days=i)],
        )
        for i in range(7)
    ]

    recent_rows = db.execute(
        select(AudioJob, User.email)
        .join(User, User.id == AudioJob.user_id)
        .order_by(AudioJob.created_at.desc())
        .limit(5)
    ).all()

    recent_activity = [
        AdminRecentActivity(
            id=job.id,
            file_name=_file_name(job),
            owner_email=email,
            status=_ui_status(job),
            created_at=job.created_at,
        )
        for job, email in recent_rows
    ]

    return AdminDashboardResponse(
        total_users=total_users,
        total_files=total_files,
        processing_jobs=processing_jobs,
        total_storage_bytes=total_storage_bytes,
        success_jobs=success_jobs,
        failed_jobs=failed_jobs,
        pending_jobs=pending_jobs,
        average_processing_sec=average_processing_sec,
        uploads_7d=uploads_7d,
        recent_activity=recent_activity,
    )


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

def list_users(db: Session) -> list[AdminUserResponse]:
    rows = db.execute(
        select(
            User,
            func.count(AudioJob.id).label("file_count"),
        )
        .outerjoin(AudioJob, AudioJob.user_id == User.id)
        .group_by(User.id)
        .order_by(User.created_at.desc())
    ).all()

    return [
        _to_user_response(user, int(file_count or 0))
        for user, file_count in rows
    ]


def create_user(
    db: Session,
    *,
    full_name: str,
    email: str,
    password: str,
    role: UserRole,
) -> AdminUserResponse:
    normalized_email = email.strip().lower()

    existing = db.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    if existing is not None:
        raise ConflictError("Email này đã được đăng ký")

    user = User(
        full_name=full_name.strip(),
        email=normalized_email,
        password_hash=hash_password(password),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return _to_user_response(user, 0)


def update_user_status(
    db: Session,
    *,
    admin_id: uuid.UUID,
    user_id: uuid.UUID,
    is_active: bool,
) -> AdminUserResponse:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError("Không tìm thấy tài khoản")

    if user.id == admin_id and not is_active:
        raise BadRequestError("Bạn không thể tự khóa tài khoản đang đăng nhập")

    user.is_active = is_active
    db.commit()

    if not is_active:
        auth_service.revoke_all_refresh_tokens(db, user.id)

    file_count = int(
        db.scalar(
            select(func.count(AudioJob.id)).where(AudioJob.user_id == user.id)
        )
        or 0
    )
    return _to_user_response(user, file_count)


def delete_user(
    db: Session,
    *,
    admin_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError("Không tìm thấy tài khoản")

    if user.id == admin_id:
        raise BadRequestError("Bạn không thể tự xóa tài khoản đang đăng nhập")

    db.delete(user)
    db.commit()


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def list_files(db: Session) -> list[AdminFileResponse]:
    rows = db.execute(
        select(AudioJob, User)
        .join(User, User.id == AudioJob.user_id)
        .order_by(AudioJob.created_at.desc())
    ).all()

    job_ids = [job.id for job, _user in rows]
    transcript_by_job: dict[uuid.UUID, list[str]] = defaultdict(list)

    if job_ids:
        segment_rows = db.execute(
            select(
                TranscriptSegment.job_id,
                TranscriptSegment.text_cleaned,
                TranscriptSegment.text_raw,
            )
            .where(TranscriptSegment.job_id.in_(job_ids))
            .order_by(
                TranscriptSegment.job_id,
                TranscriptSegment.start_ms,
            )
        ).all()

        for job_id, cleaned, raw in segment_rows:
            if job_id is None:
                continue
            text = (cleaned or raw or "").strip()
            if text:
                transcript_by_job[job_id].append(text)

    result: list[AdminFileResponse] = []
    for job, owner in rows:
        transcript = " ".join(transcript_by_job.get(job.id, [])) or None

        result.append(
            AdminFileResponse(
                id=job.id,
                name=_file_name(job),
                owner=owner.full_name,
                owner_email=owner.email,
                file_type=_file_type(job.source_object_key),
                file_size_bytes=job.file_size_bytes,
                duration_sec=job.duration_sec,
                created_at=job.created_at,
                status=_ui_status(job),
                summary=job.summary_text,
                transcript=transcript,
                error=(
                    "Đã hủy bởi quản trị viên"
                    if job.error_message
                    and job.error_message.startswith(_CANCEL_MARKER)
                    else job.error_message
                ),
            )
        )

    return result


def delete_file(db: Session, job_id: uuid.UUID) -> None:
    job = db.get(AudioJob, job_id)
    if job is None:
        raise NotFoundError("Không tìm thấy file")

    # Tái sử dụng toàn bộ logic hiện có:
    # dừng RQ -> xóa R2 -> citations/facts/transcript -> audio_job.
    voice_service.delete_audio_job(db, job.user_id, job.id)


# ---------------------------------------------------------------------------
# AI Monitor
# ---------------------------------------------------------------------------

def list_jobs(db: Session) -> list[AdminJobResponse]:
    jobs = list(
        db.scalars(
            select(AudioJob).order_by(AudioJob.created_at.desc())
        ).all()
    )

    return [
        AdminJobResponse(
            id=job.id,
            file_name=_file_name(job),
            step=_step(job),
            progress=_progress(job),
            elapsed_sec=_elapsed_sec(job),
            status=_ui_status(job),
            error=(
                "Đã hủy bởi quản trị viên"
                if job.error_message
                and job.error_message.startswith(_CANCEL_MARKER)
                else job.error_message
            ),
            progress_stt=job.progress_stt,
            progress_diarize=job.progress_diarize,
            rq_job_id=job.rq_job_id,
        )
        for job in jobs
    ]


def _has_transcript(db: Session, job_id: uuid.UUID) -> bool:
    segment_id = db.scalar(
        select(TranscriptSegment.id)
        .where(TranscriptSegment.job_id == job_id)
        .limit(1)
    )
    return segment_id is not None


def retry_job(db: Session, job_id: uuid.UUID) -> None:
    job = db.get(AudioJob, job_id)
    if job is None:
        raise NotFoundError("Không tìm thấy job")

    if job.status == AudioJobStatus.PROCESSING:
        raise BadRequestError("Job này đang được xử lý")

    # Nếu transcript đã có mà summary chưa hoàn thành -> retry phần tóm tắt.
    # Nếu chưa có transcript -> chạy lại PhoWhisper.
    target = summarize_job if _has_transcript(db, job.id) else transcribe_job
    stage = (
        "đang chờ chạy lại phần tóm tắt"
        if target is summarize_job
        else "đang chờ chạy lại voice-to-text"
    )

    settings = get_settings()
    try:
        rq_job = get_queue().enqueue(
            target,
            job.id,
            retry=Retry(
                max=settings.rq_max_retry,
                interval=[30, 120],
            ),
        )
    except RedisError as exc:
        raise ExternalServiceError(
            "Không đưa được job vào Redis/RQ"
        ) from exc

    job.rq_job_id = rq_job.id
    job.status = AudioJobStatus.PROCESSING
    job.progress_stage = stage
    job.progress_stt = None
    job.progress_diarize = None
    job.error_message = None
    job.completed_at = None
    db.commit()


def cancel_job(db: Session, job_id: uuid.UUID) -> None:
    job = db.get(AudioJob, job_id)
    if job is None:
        raise NotFoundError("Không tìm thấy job")

    if job.status != AudioJobStatus.PROCESSING:
        raise BadRequestError("Chỉ có thể hủy job đang xử lý")

    try:
        voice_service._dung_rq_job_neu_dang_chay(job)
    except Exception as exc:
        raise ExternalServiceError(
            "Không thể gửi lệnh dừng tới RQ worker"
        ) from exc

    job.status = AudioJobStatus.ERROR
    job.progress_stage = None
    job.error_message = f"{_CANCEL_MARKER} Đã hủy bởi quản trị viên"
    job.progress_stt = None
    job.progress_diarize = None
    job.completed_at = datetime.now(UTC)
    db.commit()
