"""API module Voice Intelligence: upload → voice-to-text → tóm tắt.

Hai bước AI chạy nền qua `BackgroundTasks` và trả về 202 ngay, KHÔNG chờ xong: PhoWhisper
mất vài chục giây tới vài phút, giữ kết nối HTTP suốt thời gian đó sẽ timeout ở proxy.
Frontend gọi `GET /voice/jobs/{id}` để theo dõi `status` + `progress_stage`.

FastAPI chạy background task dạng `def` thường trong threadpool nên không chặn event loop.
Đây vẫn là giải pháp TẠM cho tới khi có RQ/Celery (`.claude/claude.md` §8) — hạn chế thật:
task chết theo tiến trình web, restart server giữa chừng thì job kẹt ở `processing`.
"""

import uuid

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    UploadFile,
    status,
)

from src.api.deps import (
    CurrentUser,
    DbSession,
)
from src.core.exceptions import BadRequestError
from src.db.enums import AudioJobStatus
from src.models.voice import (
    AudioJobResponse,
    JobSummaryResponse,
    TranscriptResponse,
)
from src.services import voice_service
from src.services.audio_pipeline_service import (
    summarize_job,
    transcribe_job,
)


router = APIRouter(
    prefix="/voice",
    tags=["Voice"],
)


MAX_FILE_SIZE = 100 * 1024 * 1024


@router.post(
    "/jobs",
    response_model=AudioJobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload file lên R2 và tạo audio job",
)
async def create_voice_job(
    db: DbSession,
    user: CurrentUser,
    file: UploadFile = File(
        ...,
        description="File MP3, WAV, M4A hoặc MP4",
    ),
    title: str | None = Form(
        default=None,
        max_length=255,
        description=(
            "Tên hiển thị. Nếu bỏ trống "
            "backend sẽ dùng tên file."
        ),
    ),
) -> AudioJobResponse:
    filename = file.filename or ""

    if not filename:
        raise BadRequestError(
            "Không xác định được tên file"
        )

    # Chỉ đọc tối đa MAX + 1 byte để phát hiện
    # file quá dung lượng mà không đọc vô hạn.
    file_data = await file.read(
        MAX_FILE_SIZE + 1
    )

    await file.close()

    if len(file_data) > MAX_FILE_SIZE:
        raise BadRequestError(
            "Dung lượng file không được vượt quá 100 MB"
        )

    return voice_service.create_audio_job(
        db,
        user.id,
        file_data=file_data,
        filename=filename,
        content_type=(
            file.content_type
            or "application/octet-stream"
        ),
        title=title,
    )


@router.get(
    "/jobs",
    response_model=list[AudioJobResponse],
    summary="Danh sách file đã tải lên của tôi",
)
def list_voice_jobs(
    db: DbSession,
    user: CurrentUser,
    limit: int = 50,
) -> list[AudioJobResponse]:
    return voice_service.list_jobs(
        db,
        user.id,
        limit=min(limit, 200),
    )


@router.get(
    "/jobs/{job_id}",
    response_model=AudioJobResponse,
    summary="Trạng thái một job (frontend poll khi đang xử lý)",
)
def get_voice_job(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> AudioJobResponse:
    return voice_service.get_job(
        db,
        user.id,
        job_id,
    )


@router.post(
    "/jobs/{job_id}/transcribe",
    response_model=AudioJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Chạy voice-to-text (PhoWhisper) cho file đã upload",
)
def start_transcribe(
    db: DbSession,
    user: CurrentUser,
    background: BackgroundTasks,
    job_id: uuid.UUID,
) -> AudioJobResponse:
    job = voice_service.get_job(
        db,
        user.id,
        job_id,
    )

    if job.status == AudioJobStatus.PROCESSING:
        raise BadRequestError(
            "File này đang được xử lý, vui lòng đợi"
        )

    background.add_task(
        transcribe_job,
        job_id,
    )

    return job


@router.get(
    "/jobs/{job_id}/transcript",
    response_model=TranscriptResponse,
    summary="Lấy transcript đã nhận dạng",
)
def get_transcript(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> TranscriptResponse:
    return voice_service.get_transcript(
        db,
        user.id,
        job_id,
    )


@router.post(
    "/jobs/{job_id}/summarize",
    response_model=AudioJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Chạy 4 agent tóm tắt trên transcript đã có",
)
def start_summarize(
    db: DbSession,
    user: CurrentUser,
    background: BackgroundTasks,
    job_id: uuid.UUID,
) -> AudioJobResponse:
    job = voice_service.get_job(
        db,
        user.id,
        job_id,
    )

    if job.status == AudioJobStatus.PROCESSING:
        raise BadRequestError(
            "File này đang được xử lý, vui lòng đợi"
        )

    # Chặn ở đây thay vì để worker chạy rồi mới báo lỗi: bấm nhầm thứ tự là chuyện
    # thường, trả lỗi ngay trong response thì user sửa được liền.
    if not job.has_transcript:
        raise BadRequestError(
            "Cần chạy voice-to-text trước khi tóm tắt"
        )

    background.add_task(
        summarize_job,
        job_id,
    )

    return job


@router.get(
    "/jobs/{job_id}/summary",
    response_model=JobSummaryResponse,
    summary="Lấy bản tóm tắt, trích dẫn nguồn và mốc highlight",
)
def get_summary(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> JobSummaryResponse:
    return voice_service.get_summary(
        db,
        user.id,
        job_id,
    )