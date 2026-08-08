"""Business logic cho module upload file audio/video."""

import re
import uuid
from io import BytesIO
from pathlib import Path

from sqlalchemy.orm import Session

from src.core.exceptions import (
    BadRequestError,
    ExternalServiceError,
)
from src.core.logging import get_logger
from src.db.enums import AudioJobStatus
from src.db.models import AudioJob
from src.models.voice import AudioJobResponse
from src.services.storage_service import (
    StorageError,
    get_storage_service,
)

logger = get_logger(__name__)


ALLOWED_CONTENT_TYPES = {
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/mp4",
    "video/mp4",
    "audio/x-m4a",
    "audio/m4a",
}

ALLOWED_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".m4a",
    ".mp4",
}

MAX_FILE_SIZE = 100 * 1024 * 1024


def _sanitize_filename(filename: str) -> str:
    """Làm sạch tên file trước khi dùng làm R2 object key."""

    filename = Path(filename).name

    if not filename:
        filename = "audio.mp3"

    stem = Path(filename).stem
    suffix = Path(filename).suffix.lower()

    # Giữ chữ, số, dấu -, _, .; các ký tự khác đổi thành "_".
    safe_stem = re.sub(
        r"[^\w\-]+",
        "_",
        stem,
        flags=re.UNICODE,
    )

    safe_stem = safe_stem.strip("_")

    if not safe_stem:
        safe_stem = "audio"

    return f"{safe_stem}{suffix}"


def _default_title(filename: str) -> str:
    """Nếu user không nhập title thì dùng tên file bỏ extension."""

    title = Path(filename).stem.strip()

    if not title:
        return "File âm thanh"

    return title[:255]


def _to_response(job: AudioJob) -> AudioJobResponse:
    return AudioJobResponse(
        id=job.id,
        user_id=job.user_id,
        title=job.title,
        status=job.status,
        source_object_key=job.source_object_key,
        file_size_bytes=job.file_size_bytes,
        duration_sec=job.duration_sec,
        summary_text=job.summary_text,
        highlight_object_key=job.highlight_object_key,
        error_message=job.error_message,
        completed_at=job.completed_at,
        created_at=job.created_at,
    )


def create_audio_job(
    db: Session,
    user_id: uuid.UUID,
    *,
    file_data: bytes,
    filename: str,
    content_type: str,
    title: str | None = None,
) -> AudioJobResponse:
    """Upload file lên R2 rồi tạo record audio_jobs."""

    if not file_data:
        raise BadRequestError(
            "File tải lên không có dữ liệu"
        )

    if len(file_data) > MAX_FILE_SIZE:
        raise BadRequestError(
            "Dung lượng file không được vượt quá 100 MB"
        )

    extension = Path(filename).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise BadRequestError(
            "Chỉ hỗ trợ file MP3, WAV, M4A hoặc MP4"
        )

    normalized_content_type = (
        content_type or ""
    ).lower().strip()

    base_content_type = normalized_content_type.split(
        ";",
        1,
    )[0]

    if (
        base_content_type
        and base_content_type not in ALLOWED_CONTENT_TYPES
    ):
        raise BadRequestError(
            "Định dạng file không được hỗ trợ"
        )

    job_id = uuid.uuid4()

    safe_filename = _sanitize_filename(
        filename
    )

    object_key = (
        f"audio/"
        f"{user_id}/"
        f"{job_id}/"
        f"{safe_filename}"
    )

    normalized_title = (
        title.strip()
        if title and title.strip()
        else _default_title(filename)
    )

    if len(normalized_title) > 255:
        raise BadRequestError(
            "Tiêu đề không được vượt quá 255 ký tự"
        )

    storage = get_storage_service()

    uploaded = False

    try:
        storage.upload_file(
            file_obj=BytesIO(file_data),
            object_key=object_key,
            content_type=(
                base_content_type
                or "application/octet-stream"
            ),
        )

        uploaded = True

        job = AudioJob(
            id=job_id,
            user_id=user_id,
            title=normalized_title,
            status=AudioJobStatus.PENDING,
            source_object_key=object_key,
            file_size_bytes=len(file_data),
            duration_sec=None,
            summary_text=None,
            highlight_object_key=None,
            error_message=None,
            completed_at=None,
        )

        db.add(job)
        db.commit()
        db.refresh(job)

        return _to_response(job)

    except StorageError as exc:
        db.rollback()

        raise ExternalServiceError(
            "Không thể upload file lên Cloudflare R2"
        ) from exc

    except Exception:
        db.rollback()

        if uploaded:
            try:
                storage.delete_file(
                    object_key
                )
            except StorageError:
                logger.exception(
                    "Không thể xóa file R2 sau khi lưu "
                    "audio_jobs thất bại: %s",
                    object_key,
                )

        raise