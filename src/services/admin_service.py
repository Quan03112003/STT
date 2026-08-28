"""Business logic cho Admin Dashboard, Users, Files và AI Monitor."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from redis.exceptions import RedisError
from rq import Retry
from sqlalchemy import case, func, select, union_all
from sqlalchemy.exc import SQLAlchemyError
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
from src.db.models import (
    AgentInvocation,
    AudioJob,
    FilledDocument,
    Meeting,
    MeetingParticipant,
    Message,
    TranscriptSegment,
    User,
)
from src.models.admin import (
    AdminAgentUsage,
    AdminDashboardResponse,
    AdminFeatureUsage,
    AdminFileResponse,
    AdminJobResponse,
    AdminRecentActivity,
    AdminUploadPoint,
    AdminUserActivityPoint,
    AdminUserActivityResponse,
    AdminUserAgentUsage,
    AdminUserResponse,
)
from src.queue import get_queue
from src.services import auth_service, voice_service
from src.services.agent_telemetry_service import AGENT_CATALOG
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

    activity_first_day = today - timedelta(days=13)
    activity_start_dt = datetime.combine(
        activity_first_day,
        datetime.min.time(),
        tzinfo=UTC,
    )

    new_user_dates = db.scalars(
        select(User.created_at).where(User.created_at >= activity_start_dt)
    ).all()
    new_users_by_date: dict[date, int] = defaultdict(int)
    for created_at in new_user_dates:
        value = created_at
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        new_users_by_date[value.date()] += 1

    # "Người dùng hoạt động" là tài khoản có ít nhất một thao tác thực tế trong
    # ngày: upload/xử lý audio, gửi tin nhắn, tạo phòng họp hoặc tạo tài liệu.
    activity_events = union_all(
        select(
            AudioJob.user_id.label("user_id"),
            func.date(AudioJob.created_at).label("activity_date"),
        ).where(AudioJob.created_at >= activity_start_dt),
        select(
            Message.sender_id.label("user_id"),
            func.date(Message.created_at).label("activity_date"),
        ).where(
            Message.created_at >= activity_start_dt,
            Message.sender_id.is_not(None),
        ),
        select(
            Meeting.host_id.label("user_id"),
            func.date(Meeting.created_at).label("activity_date"),
        ).where(Meeting.created_at >= activity_start_dt),
        select(
            FilledDocument.user_id.label("user_id"),
            func.date(FilledDocument.created_at).label("activity_date"),
        ).where(FilledDocument.created_at >= activity_start_dt),
    ).subquery()

    active_rows = db.execute(
        select(
            activity_events.c.activity_date,
            func.count(func.distinct(activity_events.c.user_id)),
        )
        .group_by(activity_events.c.activity_date)
        .order_by(activity_events.c.activity_date)
    ).all()
    active_users_by_date = {
        (value if isinstance(value, date) else date.fromisoformat(str(value))): int(count)
        for value, count in active_rows
    }

    user_activity_14d = [
        AdminUserActivityPoint(
            date=(activity_first_day + timedelta(days=i)).isoformat(),
            new_users=new_users_by_date[activity_first_day + timedelta(days=i)],
            active_users=active_users_by_date.get(
                activity_first_day + timedelta(days=i),
                0,
            ),
        )
        for i in range(14)
    ]
    active_users_7d = int(
        db.scalar(
            select(func.count(func.distinct(activity_events.c.user_id))).where(
                activity_events.c.activity_date >= today - timedelta(days=6)
            )
        )
        or 0
    )

    feature_counts = {
        "voice": int(db.scalar(select(func.count(AudioJob.id))) or 0),
        "chat": int(
            db.scalar(
                select(func.count(Message.id)).where(Message.sender_id.is_not(None))
            )
            or 0
        ),
        "meeting": int(db.scalar(select(func.count(Meeting.id))) or 0),
        "document": int(db.scalar(select(func.count(FilledDocument.id))) or 0),
    }
    feature_labels = {
        "voice": "Chuyển giọng nói",
        "chat": "Nhắn tin",
        "meeting": "Phòng họp",
        "document": "Tạo tài liệu",
    }
    feature_usage = [
        AdminFeatureUsage(key=key, label=feature_labels[key], count=count)
        for key, count in sorted(
            feature_counts.items(),
            key=lambda item: item[1],
            reverse=True,
        )
    ]

    try:
        agent_rows = db.execute(
            select(
                AgentInvocation.agent_key,
                func.count(AgentInvocation.id),
                func.sum(
                    case((AgentInvocation.success.is_(False), 1), else_=0)
                ),
            ).group_by(AgentInvocation.agent_key)
        ).all()
    except SQLAlchemyError:
        # Deployment chưa chạy migration telemetry vẫn phải mở được Admin Dashboard.
        db.rollback()
        agent_rows = []
    agent_counts = {
        key: (int(count), int(failed_count or 0))
        for key, count, failed_count in agent_rows
    }
    agent_usage = [
        AdminAgentUsage(
            key=key,
            label=label,
            count=agent_counts.get(key, (0, 0))[0],
            failed_count=agent_counts.get(key, (0, 0))[1],
        )
        for key, label in AGENT_CATALOG.items()
    ]
    agent_usage.sort(key=lambda item: item.count, reverse=True)
    total_agent_calls = sum(item.count for item in agent_usage)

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
        user_activity_14d=user_activity_14d,
        feature_usage=feature_usage,
        active_users_7d=active_users_7d,
        total_agents=len(AGENT_CATALOG),
        total_agent_calls=total_agent_calls,
        agent_usage=agent_usage,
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


def get_user_activity(
    db: Session,
    user_id: uuid.UUID,
) -> AdminUserActivityResponse:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError("Không tìm thấy tài khoản")

    total_files, total_storage_bytes, last_file_at = db.execute(
        select(
            func.count(AudioJob.id),
            func.coalesce(func.sum(AudioJob.file_size_bytes), 0),
            func.max(AudioJob.created_at),
        ).where(AudioJob.user_id == user_id)
    ).one()

    meetings_hosted = int(
        db.scalar(
            select(func.count(Meeting.id)).where(Meeting.host_id == user_id)
        )
        or 0
    )
    meetings_joined = int(
        db.scalar(
            select(func.count(func.distinct(MeetingParticipant.meeting_id)))
            .join(Meeting, Meeting.id == MeetingParticipant.meeting_id)
            .where(
                MeetingParticipant.user_id == user_id,
                Meeting.host_id != user_id,
            )
        )
        or 0
    )
    last_hosted_at = db.scalar(
        select(func.max(Meeting.created_at)).where(Meeting.host_id == user_id)
    )
    last_joined_at = db.scalar(
        select(func.max(MeetingParticipant.joined_at)).where(
            MeetingParticipant.user_id == user_id
        )
    )

    try:
        agent_rows = db.execute(
            select(
                AgentInvocation.agent_key,
                func.count(AgentInvocation.id),
                func.sum(
                    case((AgentInvocation.success.is_(False), 1), else_=0)
                ),
                func.coalesce(func.sum(AgentInvocation.input_tokens), 0),
                func.coalesce(func.sum(AgentInvocation.output_tokens), 0),
                func.max(AgentInvocation.created_at),
            )
            .where(AgentInvocation.user_id == user_id)
            .group_by(AgentInvocation.agent_key)
        ).all()
    except SQLAlchemyError:
        # Cho phép mở chi tiết user trong khoảng deployment chưa chạy migration mới.
        db.rollback()
        agent_rows = []

    agent_usage = [
        AdminUserAgentUsage(
            key=key,
            label=AGENT_CATALOG.get(key, key.replace("_", " ").title()),
            call_count=int(call_count),
            failed_count=int(failed_count or 0),
            input_tokens=int(input_tokens or 0),
            output_tokens=int(output_tokens or 0),
            total_tokens=int(input_tokens or 0) + int(output_tokens or 0),
            last_used_at=last_used_at,
        )
        for (
            key,
            call_count,
            failed_count,
            input_tokens,
            output_tokens,
            last_used_at,
        ) in agent_rows
    ]
    agent_usage.sort(key=lambda item: item.call_count, reverse=True)

    total_input_tokens = sum(item.input_tokens for item in agent_usage)
    total_output_tokens = sum(item.output_tokens for item in agent_usage)
    activity_times = [
        value
        for value in (
            last_file_at,
            last_hosted_at,
            last_joined_at,
            *(item.last_used_at for item in agent_usage),
        )
        if value is not None
    ]

    return AdminUserActivityResponse(
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        total_files=int(total_files or 0),
        total_storage_bytes=int(total_storage_bytes or 0),
        meetings_hosted=meetings_hosted,
        meetings_joined=meetings_joined,
        total_meetings=meetings_hosted + meetings_joined,
        total_agent_calls=sum(item.call_count for item in agent_usage),
        total_input_tokens=total_input_tokens,
        total_output_tokens=total_output_tokens,
        total_tokens=total_input_tokens + total_output_tokens,
        last_active_at=max(activity_times) if activity_times else None,
        agent_usage=agent_usage,
    )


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
