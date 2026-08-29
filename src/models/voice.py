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
from src.models.operation import OperationStateResponse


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

    # Hai thanh riêng chứ không gộp: STT (GPU Modal) nhanh hơn diarization (CPU) nhiều
    # lần, gộp lại thì thanh vọt lên rồi đứng im rất lâu — nhìn như treo.
    progress_stt: int | None = Field(
        default=None,
        description=(
            "Tiến độ nhận dạng giọng nói 0-100. "
            "None = chưa chạy hoặc đã xong."
        ),
    )

    progress_diarize: int | None = Field(
        default=None,
        description=(
            "Tiến độ tách người nói 0-100. "
            "None = chưa chạy hoặc không có model."
        ),
    )

    num_speakers: int | None = Field(
        default=None,
        description=(
            "Số người nói đã chọn khi chạy nhận dạng. "
            "None = tự nhận dạng."
        ),
        ge=1,
        le=20,
    )

    for_contract: bool = Field(
        default=False,
        description=(
            "Bật cho job dùng để tự động điền hợp đồng/biên bản — chỉ job này bị chặn "
            "POST .../summarize (409) khi còn đoạn transcript needs_review=True (HITL #1). "
            "Đặt lúc tạo job hoặc qua PATCH .../for-contract."
        ),
    )

    stt_confidence_bypassed: bool = Field(
        default=False,
        description=(
            "Người dùng đã chủ động chấp nhận tiếp tục khi transcript không có metadata "
            "độ tin cậy STT. Không thay đổi confidence và không duyệt các trường tài liệu."
        ),
    )

    stt_hotwords: str | None = Field(
        default=None,
        description="Tên riêng, mã và thuật ngữ ưu tiên khi nhận dạng giọng nói.",
        max_length=180,
    )

    active_operation: OperationStateResponse | None = Field(
        default=None,
        description="Lượt retranscribe/summary hiện tại; lưu bền trong Redis, không chỉ React state.",
    )


class TuTrongDoan(BaseModel):
    """Một từ trong đoạn, kèm xác suất STT gán cho chính từ đó."""

    text: str
    start_ms: int
    end_ms: int
    p: float | None = Field(
        default=None,
        description="Xác suất 0..1; None = từ này không có tín hiệu (nhánh fallback).",
    )


class CuratorSpan(BaseModel):
    """Một mảnh hiển thị của đoạn, kèm xuất xứ RAW ↔ CLEANED.

    Đây là thứ cho phép UI tô VÀNG đúng chữ Curator đã sửa thay vì tô cả đoạn, mà vẫn
    bấm-nghe được đúng khúc audio gốc.
    """

    text: str = Field(description="Chữ hiển thị (bản đã làm sạch).")
    raw_text: str | None = Field(
        default=None,
        description="Nguyên văn PhoWhisper của mảnh này; None = bề mặt không đổi.",
    )
    status: str = Field(description='"unchanged" hoặc "curator_corrected".')
    start_ms: int | None = Field(
        default=None,
        description=(
            "Hợp mốc thời gian của các TỪ THÔ mà mảnh này thay thế. "
            "Không khôi phục được mốc từng từ thì rơi về mốc cả đoạn."
        ),
    )
    end_ms: int | None = None
    p: float | None = Field(
        default=None,
        description="Xác suất thấp nhất trong các từ thô của mảnh — để giữ logic tô ĐỎ.",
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
    suggested_person_id: uuid.UUID | None = Field(
        default=None,
        description="Voiceprint candidate; not a human-confirmed identity.",
    )
    suggested_name: str | None = None
    speaker_match_confidence: float | None = Field(default=None, ge=-1.0, le=1.0)
    speaker_match_status: str | None = Field(
        default=None,
        description="high_confidence prefills; review only displays a candidate.",
    )
    confidence: float | None = Field(
        default=None,
        description=(
            "Độ tin cậy STT (0..1) — min(word.probability) của đoạn. "
            "None = job cũ trước HITL #1, hoặc không đo được."
        ),
    )
    words: list[TuTrongDoan] | None = Field(
        default=None,
        description=(
            "Từng từ kèm xác suất, để tô đỏ đúng chữ máy nghe sai thay vì cả đoạn. "
            "None = transcribe trước khi có tính năng này → FE lùi về tô cả đoạn."
        ),
    )
    needs_review: bool = Field(
        default=False,
        description=(
            "True = confidence dưới ngưỡng, nên xác nhận/sửa trước khi tóm tắt. "
            "Chỉ CHẶN thật (409) khi AudioJobResponse.for_contract=True."
        ),
    )
    text_raw: str | None = Field(
        default=None,
        description="Nguyên văn PhoWhisper. None = bản ghi cũ không còn giữ bản thô.",
    )
    text_cleaned_by: str | None = Field(
        default=None,
        description=(
            'Ai viết bản sạch: "curator" (AI) | "human" (người dùng sửa tay) | '
            "None (chưa có bản sạch, hoặc bản ghi cũ không rõ tác giả)."
        ),
    )
    curator_called: bool = Field(
        default=False,
        description=(
            "True = AI Curator đã đổi nội dung đoạn này (provenance = curator). "
            "Bản người dùng sửa tay KHÔNG bật cờ này."
        ),
    )
    curator_spans: list[CuratorSpan] | None = Field(
        default=None,
        description=(
            "Xuất xứ từng chữ khi có bản sạch. None = job cũ / chưa qua Curator → FE giữ "
            "nguyên đường hiển thị cũ (tô đỏ theo `words`)."
        ),
    )
    curator_unresolved: bool = Field(
        default=False,
        description=(
            "True = router đã gửi đoạn này sang DeepSeek nhưng nó KHÔNG sửa được gì "
            "(hoặc guard từ chối). Rủi ro còn nguyên → màn duyệt tô ĐỎ. Khác với "
            "'chưa bao giờ được xét' (không có provenance)."
        ),
    )


class PersonCandidateItem(BaseModel):
    """Một ứng viên khớp giọng — xem `VoiceprintMatcher.tim_ung_vien`."""

    person_id: uuid.UUID
    full_name: str
    similarity: float = Field(..., description="Cosine similarity 0.0–1.0, càng cao càng giống")


class SpeakerAssignmentResult(BaseModel):
    """Kết quả gán danh tính cho MỘT nhãn `SPEAKER_0x` sau khi thư ký đặt tên.

    `auto_assigned=True` nghĩa là hệ thống tự nhận ra đây là người đã gặp trước đó
    (similarity ứng viên #1 vượt ngưỡng) — vẫn trả `candidates` để FE cho phép đổi lại nếu
    AI đoán sai, đúng nguyên tắc Human-in-the-loop đã áp dụng cho `facts`.
    """

    speaker_label: str = Field(..., description="Nhãn thô gốc, vd 'SPEAKER_01'")
    assigned_person_id: uuid.UUID
    assigned_name: str
    auto_assigned: bool
    candidates: list[PersonCandidateItem] = Field(default_factory=list)


class TranscriptResponse(BaseModel):
    job_id: uuid.UUID
    title: str
    duration_sec: int | None = None
    segments: list[TranscriptSegmentItem] = Field(default_factory=list)
    confidence_coverage: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Tỷ lệ đoạn có confidence trên tổng số đoạn transcript.",
    )
    confidence_threshold: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description=(
            "Ngưỡng `stt_confidence_threshold` đang áp dụng. Trả về để frontend tô cảnh báo "
            "theo ĐÚNG ngưỡng backend, thay vì ghi cứng một con số thứ hai rồi lệch nhau khi "
            "ai đó chỉnh cấu hình."
        ),
    )
    full_text: str = Field(
        default="",
        description="Toàn bộ transcript nối liền, để copy nhanh",
    )
    speaker_assignments: list[SpeakerAssignmentResult] = Field(
        default_factory=list,
        description=(
            "Chỉ có giá trị sau PUT có đặt tên người nói — rỗng ở GET thường. "
            "Mỗi phần tử ứng với một nhãn thô vừa được đặt tên trong request này."
        ),
    )


class ForContractUpdateRequest(BaseModel):
    """Body của `PATCH /voice/jobs/{job_id}/for-contract`."""

    for_contract: bool = Field(
        ...,
        description="True = bật chặn HITL #1 cho job này (xem AudioJobResponse.for_contract)",
    )


class ConfirmReviewsResponse(BaseModel):
    """Kết quả `POST /voice/jobs/{job_id}/transcript/confirm-reviews` (lối thoát HITL #1)."""

    confirmed: int = Field(
        ...,
        description="Số đoạn vừa được hạ cờ needs_review trong lần bấm này",
    )
    remaining: int = Field(
        ...,
        description="Số đoạn còn cần xem lại — luôn 0 sau khi xác nhận hàng loạt thành công",
    )


class SegmentTextEdit(BaseModel):
    """Một dòng transcript người dùng sửa lại nội dung."""

    id: uuid.UUID
    # Một turn diarization hiện có thể chứa 1.500–1.600 từ. Cả `text_raw` lẫn
    # `text_cleaned` đều là SQLAlchemy `Text`, nên giới hạn 5.000 ký tự ở riêng request
    # sửa tay đã từ chối dữ liệu hợp lệ mà DB vốn lưu được.
    text: str


class TranscriptEditRequest(BaseModel):
    """Body của `PUT /voice/jobs/{job_id}/transcript`.

    Hai việc tách rời, làm được độc lập: sửa câu chữ và đặt tên người nói. Client chỉ gửi
    những gì thực sự đổi — không cần gửi lại toàn bộ transcript mỗi lần xác nhận.
    """

    segments: list[SegmentTextEdit] = Field(
        default_factory=list,
        description="Các dòng có sửa nội dung (id + text mới)",
    )

    speaker_names: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Nhãn nhận diện thô (vd 'SPEAKER_01') -> tên thật người dùng gán. "
            "Áp dụng cho MỌI đoạn trong job mang đúng nhãn thô đó."
        ),
    )


class AudioPlaybackUrlResponse(BaseModel):
    url: str = Field(..., description="URL tạm thời để phát trực tiếp file gốc")
    expires_in: int = Field(..., description="Số giây URL còn hiệu lực")


class CitationItem(BaseModel):
    """Bằng chứng cho một ý tóm tắt/fact — xem bảng `citations`."""

    quote: str = Field(
        ...,
        description=(
            "Câu trích do LLM viết lại cho dễ đọc: số nói bằng chữ "
            "('mười hai phẩy sáu mươi sáu') được quy về chữ số ('12,66'), "
            "thêm dấu câu và viết hoa. KHÔNG phải nguyên văn lời nói."
        ),
    )
    text_raw: str | None = Field(
        default=None,
        description=(
            "Lời nói GỐC của đoạn (PhoWhisper, chưa qua LLM). Cần có để người "
            "rà đối chiếu độc lập: `quote` và nội dung khẳng định đều do CÙNG "
            "một lượt gọi LLM sinh ra, nên nếu nó nghe nhầm thì cả hai cùng sai "
            "một cách nhất quán — nhìn vào chỉ thấy 'khớp nhau'. Xem "
            "docs/architecture/18 §1.3."
        ),
    )
    start_ms: int
    end_ms: int
    source_type: str | None = Field(
        default=None,
        description="Loại nguồn bằng chứng ('transcript_segment'...) — xem bảng `citations`.",
    )
    source_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "ID BẢN GHI NGUỒN (vd `transcript_segments.id`). Đây là DANH TÍNH ỔN ĐỊNH của "
            "bằng chứng: nhiều fact khác nhau cùng trích một đoạn transcript sẽ dùng chung "
            "`source_id`, nhờ đó gom được thành MỘT thẻ nguồn thay vì lặp lại một đoạn ghi âm. "
            "None với bản ghi cũ chưa kèm nguồn."
        ),
    )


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
