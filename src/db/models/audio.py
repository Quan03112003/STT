"""Module Tóm tắt cuộc họp từ MP3 — `audio_jobs`, `transcript_segments`, `audio_highlights`.

Xem `database.md` §4. Xử lý bất đồng bộ (Celery/RQ), STT bằng PhoWhisper self-host.
"""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.enums import AudioJobStatus, pg_enum
from src.db.session import Base, CreatedAtMixin, uuid_pk


class AudioJob(CreatedAtMixin, Base):
    """1 lần upload mp3 = 1 job; `status` cập nhật dần để FE hiển thị tiến trình."""

    __tablename__ = "audio_jobs"
    __table_args__ = (Index("ix_audio_jobs_user_created", "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[AudioJobStatus] = mapped_column(
        pg_enum(AudioJobStatus, "audio_job_status"), nullable=False, default=AudioJobStatus.PENDING
    )
    source_object_key: Mapped[str] = mapped_column(Text, nullable=False)  # mp3 gốc trên R2 (≤500MB)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duration_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)  # kết quả tóm tắt dạng text
    # audio highlight: ffmpeg cắt + ghép đoạn gốc, KHÔNG tổng hợp giọng mới
    highlight_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)  # điền khi status=error
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    segments: Mapped[list["TranscriptSegment"]] = relationship(back_populates="job", cascade="all, delete-orphan")
    highlights: Mapped[list["AudioHighlight"]] = relationship(back_populates="job", cascade="all, delete-orphan")


class TranscriptSegment(Base):
    """Transcript của từng đoạn ~10–15 phút (chia nhỏ để giảm tải RAM / chạy song song)."""

    __tablename__ = "transcript_segments"
    __table_args__ = (Index("ix_transcript_segments_job_chunk", "job_id", "chunk_index"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("audio_jobs.id", ondelete="CASCADE"), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)  # mốc trong file gốc
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text_raw: Mapped[str | None] = mapped_column(Text, nullable=True)  # PhoWhisper trả về
    # sau bước LLM hậu xử lý (sửa lỗi giọng địa phương)
    text_cleaned: Mapped[str | None] = mapped_column(Text, nullable=True)

    job: Mapped["AudioJob"] = relationship(back_populates="segments")


class AudioHighlight(Base):
    """Danh sách mốc thời gian LLM chọn là "ý chính"; ffmpeg dùng để cắt file gốc.

    File ghép cuối cùng lưu ở `audio_jobs.highlight_object_key`.
    """

    __tablename__ = "audio_highlights"
    __table_args__ = (Index("ix_audio_highlights_job_order", "job_id", "order_index"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("audio_jobs.id", ondelete="CASCADE"), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)

    job: Mapped["AudioJob"] = relationship(back_populates="highlights")
