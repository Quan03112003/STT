"""API upload audio/video cho module Voice Intelligence."""

from fastapi import (
    APIRouter,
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
from src.models.voice import AudioJobResponse
from src.services import voice_service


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