"""Schema (DTO) của domain "meeting" — phòng họp trực tuyến."""

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from src.models.operation import OperationStateResponse
from src.models.voice import CuratorSpan, TuTrongDoan


class CreateMeetingRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255, description="Tiêu đề cuộc họp")
    password: str | None = Field(default=None, max_length=64, description="Mật khẩu phòng (tuỳ chọn)")


class CreateOfflineMeetingRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255, description="Tiêu đề cuộc họp offline")


class OfflineLiveTranscriptSegment(BaseModel):
    start_ms: int
    end_ms: int
    speaker_label: str
    text: str


class OfflineLiveTranscriptResponse(BaseModel):
    meeting_id: uuid.UUID
    status: str
    last_received_sequence: int = -1
    last_processed_sequence: int = -1
    lag_chunks: int = 0
    last_error: str | None = None
    segments: list[OfflineLiveTranscriptSegment] = Field(default_factory=list)


class JoinMeetingRequest(BaseModel):
    room_name: str = Field(..., min_length=3, max_length=255, description="Mã phòng (VD: PHONG-AB12-CD34)")
    password: str | None = Field(default=None, max_length=64, description="Mật khẩu nếu phòng có bảo vệ")


class SendMeetingMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=5000, description="Nội dung tin nhắn trong phòng")


class SendMeetingInviteRequest(BaseModel):
    email: EmailStr = Field(..., description="Email người nhận thư mời")


class MeetingInviteResponse(BaseModel):
    id: uuid.UUID
    meeting_id: uuid.UUID
    meeting_title: str
    room_name: str
    invited_by_name: str
    created_at: datetime


class UpdateMeetingMediaRequest(BaseModel):
    is_muted: bool | None = Field(default=None, description="Trạng thái tắt mic")
    is_camera_off: bool | None = Field(default=None, description="Trạng thái tắt camera")


class MeetingParticipantResponse(BaseModel):
    user_id: uuid.UUID = Field(..., description="ID tài khoản người tham gia")
    email: str = Field(..., description="Email")
    full_name: str = Field(..., description="Tên hiển thị")
    avatar_url: str | None = Field(default=None, description="Ảnh đại diện")
    is_host: bool = Field(..., description="Có phải chủ phòng không")
    is_muted: bool = Field(..., description="Đang tắt mic")
    is_camera_off: bool = Field(..., description="Đang tắt camera")
    joined_at: datetime = Field(..., description="Thời điểm vào phòng")
    left_at: datetime | None = Field(default=None, description="Thời điểm rời phòng (null = đang trong phòng)")


class MeetingMessageResponse(BaseModel):
    id: uuid.UUID = Field(..., description="ID tin nhắn")
    meeting_id: uuid.UUID = Field(..., description="ID cuộc họp")
    sender_id: uuid.UUID = Field(..., description="ID người gửi")
    sender_name: str = Field(..., description="Tên người gửi")
    content: str = Field(..., description="Nội dung")
    created_at: datetime = Field(..., description="Thời điểm gửi")


class MeetingResponse(BaseModel):
    id: uuid.UUID = Field(..., description="ID cuộc họp")
    title: str = Field(..., description="Tiêu đề")
    room_name: str = Field(..., description="Mã phòng công khai")
    mode: str = Field(default="online", description="online | offline")
    status: str = Field(..., description="scheduled | live | ended")
    host_id: uuid.UUID = Field(..., description="ID chủ phòng")
    has_password: bool = Field(..., description="Phòng có mật khẩu không")
    started_at: datetime | None = Field(default=None, description="Bắt đầu")
    ended_at: datetime | None = Field(default=None, description="Kết thúc")
    duration_sec: int = Field(default=0, description="Thời lượng (giây)")
    recording_url: str | None = Field(default=None, description="URL tải ghi âm nếu có")
    progress_stage: str | None = Field(default=None, description="Mã bước xử lý nền hiện tại")
    progress_pct: int | None = Field(default=None, ge=0, le=100, description="Tiến độ xử lý nền")
    participants: list[MeetingParticipantResponse] = Field(default_factory=list, description="Thành viên thật (user)")
    messages: list[MeetingMessageResponse] = Field(default_factory=list, description="Lịch sử chat trong phòng")


class MeetingSummaryResponse(BaseModel):
    id: uuid.UUID = Field(..., description="ID cuộc họp")
    title: str = Field(..., description="Tiêu đề")
    room_name: str = Field(..., description="Mã phòng")
    mode: str = Field(default="online", description="online | offline")
    status: str = Field(..., description="Trạng thái")
    is_host: bool = False
    has_transcript: bool = False
    has_summary: bool = False
    processing_status: str = Field(default="ready", description="live | processing | transcript_ready | ready | failed")
    progress_stage: str | None = Field(default=None, description="Mã bước xử lý nền hiện tại")
    progress_pct: int | None = Field(default=None, ge=0, le=100, description="Tiến độ xử lý nền")
    created_at: datetime
    started_at: datetime | None = Field(default=None, description="Bắt đầu")
    ended_at: datetime | None = Field(default=None, description="Kết thúc")
    duration_sec: int = Field(default=0, description="Thời lượng (giây)")
    recording_url: str | None = Field(default=None, description="URL tải ghi âm nếu có")
    participant_count: int = Field(default=0, description="Số người đã tham gia")


class LiveKitTokenResponse(BaseModel):
    """Token để FE kết nối LiveKit Cloud (SFU)."""

    token: str = Field(..., description="JWT AccessToken LiveKit")
    url: str = Field(..., description="wss://… LiveKit server URL")
    room_name: str = Field(..., description="Tên phòng LiveKit (= meetings.room_name)")
    identity: str = Field(..., description="Participant identity (= user_id)")


class MeetingSpeakerRecordingItem(BaseModel):
    """1 file MP3 mic của đúng 1 người trong cuộc họp."""

    user_id: uuid.UUID
    full_name: str
    is_host: bool
    download_url: str
    file_size_bytes: int | None = None
    filename: str
    start_ms: int = Field(default=0, ge=0, description="Mốc bắt đầu file so với started_at cuộc họp")
    end_ms: int = Field(default=0, ge=0, description="Mốc kết thúc file (start_ms + duration)")


# ---- Transcript JSON (blocks → segments) — nguồn sự thật là `transcript_segments` ----


class MeetingTranscriptSegmentIn(BaseModel):
    """Một câu STT đưa vào DB (worker / demo ingest)."""

    start_ms: int = Field(..., ge=0, description="Mốc bắt đầu (ms)")
    end_ms: int = Field(..., ge=0, description="Mốc kết thúc (ms)")
    text_raw: str = Field(..., min_length=1, description="Bản thô từ STT")
    text_cleaned: str | None = Field(default=None, description="Bản sạch LLM; trống = chưa Curator")
    speaker_label: str | None = Field(default=None, max_length=255, description="Nhãn hiển thị")
    speaker_user_id: uuid.UUID | None = Field(default=None, description="User trong phòng (nếu map được)")
    chunk_index: int | None = Field(default=None, ge=0, description="Index chunk STT (tuỳ chọn)")


class IngestMeetingTranscriptRequest(BaseModel):
    """Ghi đè toàn bộ transcript của cuộc họp bằng danh sách segment phẳng."""

    segments: list[MeetingTranscriptSegmentIn] = Field(default_factory=list)


class MeetingTranscriptSpeaker(BaseModel):
    speaker_user_id: uuid.UUID
    speaker_label: str
    is_host: bool
    # `speaker_label` là nhãn có tiền tố vai trò ("Host - Nguyễn Xuân Hùng"); màn duyệt cần
    # tên trần và ảnh để hiện avatar giống mọi chỗ khác trong app.
    display_name: str = ""
    avatar_url: str | None = None


class MeetingTranscriptSegmentOut(BaseModel):
    """Một đoạn transcript họp — CÙNG ngữ nghĩa hiển thị với `voice.TranscriptSegmentItem`.

    Hai màn duyệt (họp và file MP3) phải tô màu theo đúng một định nghĩa; mọi trường dưới
    đây tồn tại để màn họp không phải tự nghĩ ra luật màu thứ hai.
    """

    id: str = Field(..., description="Mã hiển thị theo thứ tự thời gian, vd S1")
    start_ms: int
    end_ms: int
    text_raw: str
    text_cleaned: str = ""
    speaker_label: str | None = None
    speaker_user_id: uuid.UUID | None = None
    confidence: float | None = Field(
        default=None,
        description="Độ tin cậy ÂM HỌC của PhoWhisper (0..1). None = không đo được.",
    )
    needs_review: bool = False
    words: list[TuTrongDoan] | None = Field(
        default=None,
        description="Từng từ kèm xác suất âm học + mốc thời gian; None = bản ghi cũ.",
    )
    text_cleaned_by: str | None = Field(
        default=None,
        description='"curator" | "human" | None (chưa có bản sạch / không rõ tác giả).',
    )
    curator_called: bool = Field(
        default=False, description="True = AI Curator đã đổi nội dung đoạn này."
    )
    curator_spans: list[CuratorSpan] | None = Field(
        default=None,
        description="Xuất xứ từng chữ; chỉ có khi tác giả bản sạch là Curator.",
    )
    curator_unresolved: bool = Field(
        default=False,
        description="True = đã qua DeepSeek nhưng không sửa được gì → tô ĐỎ.",
    )


class MeetingTranscriptBlock(BaseModel):
    block_id: str
    header: str
    start_ms: int
    end_ms: int
    segments: list[MeetingTranscriptSegmentOut]


class MeetingTranscriptResponse(BaseModel):
    """JSON export: metadata + speakers + blocks (gom từ DB, không lưu bảng blocks)."""

    meeting_id: uuid.UUID
    title: str
    total_duration_sec: int
    status: str = Field(..., description="empty | processing | done")
    progress_stage: str | None = Field(default=None, description="Trạng thái voice-to-text hiện tại")
    progress_pct: int | None = Field(default=None, ge=0, le=100, description="Tiến độ voice-to-text")
    speakers: list[MeetingTranscriptSpeaker] = Field(default_factory=list)
    blocks: list[MeetingTranscriptBlock] = Field(default_factory=list)
    active_operation: OperationStateResponse | None = None
    confidence_threshold: float = Field(
        default=0.55,
        description="Ngưỡng tô đỏ backend đang áp dụng — FE không tự đoán ngưỡng.",
    )
    recording_url: str | None = Field(
        default=None,
        description="Nguồn audio để bấm-nghe; None = cuộc họp chưa có bản ghi.",
    )
