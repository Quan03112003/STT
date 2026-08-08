"""Schema của module upload audio/video.

Module này hiện chỉ phụ trách:
- Upload file lên Cloudflare R2.
- Tạo audio_jobs.
- Trả thông tin job cho frontend.

Worker AI sẽ xử lý transcript/summary ở module khác.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from src.db.enums import AudioJobStatus


class AudioJobResponse(BaseModel):
    id: uuid.UUID = Field(
        ...,
        description="ID của audio job",
    )

    user_id: uuid.UUID = Field(
        ...,
        description="ID người upload file",
    )

    title: str = Field(
        ...,
        description="Tên hiển thị của file/job",
    )

    status: AudioJobStatus = Field(
        ...,
        description="Trạng thái xử lý hiện tại",
    )

    source_object_key: str = Field(
        ...,
        description="Object key của file trên Cloudflare R2",
    )

    file_size_bytes: int | None = Field(
        default=None,
        description="Dung lượng file tính theo byte",
    )

    duration_sec: int | None = Field(
        default=None,
        description="Thời lượng audio/video nếu đã xác định",
    )

    summary_text: str | None = Field(
        default=None,
        description="Bản tóm tắt do AI sinh sau này",
    )

    highlight_object_key: str | None = Field(
        default=None,
        description="Object key của audio highlight",
    )

    error_message: str | None = Field(
        default=None,
        description="Thông báo lỗi nếu xử lý AI thất bại",
    )

    completed_at: datetime | None = Field(
        default=None,
        description="Thời điểm AI xử lý hoàn tất",
    )

    created_at: datetime = Field(
        ...,
        description="Thời điểm tạo job",
    )