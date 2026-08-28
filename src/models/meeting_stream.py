"""Schema Pydantic (DTO) cho domain Online Meeting Streaming STT."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AudioChunkPayload(BaseModel):
    """Payload gửi chunk âm thanh PCM mono 16kHz từ trình duyệt của participant."""

    stream_session_id: str = Field(..., description="Mã phiên stream hiện tại của participant")
    participant_id: uuid.UUID = Field(..., description="ID người dùng (user_id) đang gửi microphone track")
    sequence: int = Field(..., ge=0, description="Số thứ tự chunk (bắt đầu từ 0)")
    start_ms: int = Field(..., ge=0, description="Mốc thời gian bắt đầu chunk (milliseconds tính từ đầu meeting)")
    end_ms: int = Field(..., ge=0, description="Mốc thời gian kết thúc chunk (milliseconds)")
    pcm_base64: str = Field(..., description="Dữ liệu audio PCM mono 16kHz (Int16) mã hoá base64")
    capture_started_at_ms: int | None = Field(default=None, ge=0, description="T0 epoch ms lúc bắt đầu gom transport chunk")
    chunk_ready_at_ms: int | None = Field(default=None, ge=0, description="T1 epoch ms lúc transport chunk sẵn sàng")
    client_sent_at_ms: int | None = Field(default=None, ge=0, description="Epoch ms lúc browser gửi chunk (đo latency)")


class StreamingLatencyEvent(BaseModel):
    """Diagnostic metadata browser gửi lại sau khi transcript đã render; không chứa audio/text."""

    participant_id: uuid.UUID
    stream_session_id: str
    sequence: int = Field(..., ge=0)
    utterance_id: str
    is_final: bool = False
    timing: dict[str, Any]


class AudioChunkIngestResponse(BaseModel):
    """Phản hồi sau khi tiếp nhận chunk âm thanh vào Redis Stream."""

    status: str = Field(..., description="Trạng thái tiếp nhận ('accepted', 'duplicate', 'queued')")
    sequence: int = Field(..., description="Số thứ tự chunk vừa nhận")
    received_at: datetime = Field(..., description="Thời điểm hệ thống ghi nhận chunk")


class EndStreamRequest(BaseModel):
    """Yêu cầu kết thúc stream audio của một participant khi rời phòng hoặc khi End Meeting."""

    participant_id: uuid.UUID = Field(..., description="ID người dùng kết thúc stream")
    final_sequence: int = Field(..., ge=0, description="Số sequence cuối cùng đã gửi")
    stream_session_id: str | None = Field(default=None, description="Phiên capture đang kết thúc; dùng để bỏ qua marker cũ")


class StreamParticipantStatus(BaseModel):
    """Trạng thái tiến trình stream audio của một participant trong phòng họp."""

    participant_id: uuid.UUID = Field(..., description="ID người dùng")
    participant_name: str = Field(..., description="Tên người tham gia")
    stream_session_id: str | None = Field(default=None, description="Mã phiên stream")
    last_received_sequence: int = Field(default=-1, description="Sequence lớn nhất đã nhận vào Redis")
    last_processed_sequence: int = Field(default=-1, description="Sequence lớn nhất đã được STT worker xử lý")
    is_ended: bool = Field(default=False, description="Đã gửi tín hiệu kết thúc stream hay chưa")
    pending_chunks: int = Field(default=0, description="Số chunk còn chờ xử lý trong queue")


class MeetingStreamStatusResponse(BaseModel):
    """Tổng quan trạng thái tất cả các stream trong phòng họp."""

    meeting_id: uuid.UUID = Field(..., description="ID cuộc họp")
    progress_stage: str = Field(..., description="Trạng thái cuộc họp ('live', 'flushing', 'transcript_ready')")
    participants: list[StreamParticipantStatus] = Field(default_factory=list, description="Danh sách trạng thái stream theo từng participant")


class LiveTranscriptItem(BaseModel):
    """Mẫu tin nhắn Live Transcript hiển thị thời gian thực trên UI."""

    id: str = Field(..., description="Mã nhận diện unique của đoạn transcript")
    meeting_id: uuid.UUID = Field(..., description="ID cuộc họp")
    speaker_user_id: uuid.UUID = Field(..., description="ID người nói")
    speaker_name: str = Field(..., description="Tên hiển thị người nói")
    start_ms: int = Field(..., description="Thời điểm bắt đầu (ms)")
    end_ms: int = Field(..., description="Thời điểm kết thúc (ms)")
    text: str = Field(..., description="Nội dung văn bản nhận dạng được")
    is_final: bool = Field(default=False, description="Trạng thái đoạn văn bản ('false' = partial/dở dang, 'true' = final)")
    utterance_id: str | None = None
    revision: int | None = Field(default=None, ge=0)
    display_state: str | None = Field(default=None, description="Trạng thái UX của cùng utterance")
    stream_session_id: str | None = None
    utterance_sequence: int | None = None
    utterance_started_at_ms: int | None = None
    speech_started_at_ms: int | None = None
