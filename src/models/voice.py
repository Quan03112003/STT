"""Schema của module upload audio/video.

Module này phụ trách:
- Upload file lên Cloudflare R2, tạo audio_jobs.
- Trả transcript (sau PhoWhisper) và bản tóm tắt (sau 4 agent) cho frontend.

Việc chạy STT/tóm tắt nằm ở `services/audio_pipeline_service.py`.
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

    progress_stage: str | None = Field(
        default=None,
        description=(
            "Bước đang chạy, vd 'nhận dạng giọng nói "
            "(PhoWhisper)'. Chỉ có giá trị khi "
            "status=processing."
        ),
    )

    # `status` chỉ có 4 giá trị thô nên không phân biệt được "mới upload" với "đã có
    # transcript, chưa tóm tắt" — cả hai đều có thể là `done`/`pending`. Hai cờ dưới đây
    # cho frontend biết nên bật nút nào, tính từ dữ liệu thật trong DB chứ không đoán
    # theo status (tránh phải thêm giá trị ENUM mới + migration ALTER TYPE trên Postgres).
    has_transcript: bool = Field(
        default=False,
        description="Đã có transcript_segments hay chưa",
    )

    has_summary: bool = Field(
        default=False,
        description="Đã chạy 4 agent và có summary_items hay chưa",
    )


class TranscriptSegmentItem(BaseModel):
    """Một đoạn transcript có mốc thời gian, để FE tua đúng chỗ trong audio gốc."""

    id: uuid.UUID
    start_ms: int
    end_ms: int
    text: str = Field(
        ...,
        description=(
            "Bản tốt nhất hiện có: đã qua Curator "
            "thì là text_cleaned, chưa thì text_raw."
        ),
    )
    speaker_label: str | None = Field(
        default=None,
        description=(
            "Luôn None với file MP3 đơn — Phase 1 "
            "không làm speaker diarization."
        ),
    )


class TranscriptResponse(BaseModel):
    job_id: uuid.UUID
    title: str
    duration_sec: int | None = None
    segments: list[TranscriptSegmentItem] = Field(default_factory=list)
    full_text: str = Field(
        default="",
        description="Toàn bộ transcript nối liền, để copy nhanh",
    )


class CitationItem(BaseModel):
    """Câu gốc trong transcript mà một ý tóm tắt dựa vào (xem `citations`)."""

    quote: str
    start_ms: int
    end_ms: int


class SummaryItemResponse(BaseModel):
    order_index: int
    topic: str | None = None
    content: str
    confidence: float = Field(
        ...,
        description=(
            "Critic hạ điểm khi bằng chứng yếu; "
            "< 1.0 thì FE nên gắn nhãn 'AI suy luận'."
        ),
    )
    citations: list[CitationItem] = Field(default_factory=list)


class HighlightItem(BaseModel):
    """Mốc thời gian Highlighter chọn là ý chính — ffmpeg sẽ cắt file gốc theo đây."""

    order_index: int
    start_ms: int
    end_ms: int
    label: str | None = None


class JobSummaryResponse(BaseModel):
    job_id: uuid.UUID
    summary_text: str | None = None
    items: list[SummaryItemResponse] = Field(default_factory=list)
    highlights: list[HighlightItem] = Field(default_factory=list)