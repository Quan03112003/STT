"""Module Tóm tắt cuộc họp từ MP3 — `audio_jobs`, `transcript_segments`, `audio_highlights`.

Xem `database.md` §4. Xử lý bất đồng bộ (Celery/RQ), STT bằng PhoWhisper self-host.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.enums import AudioJobStatus, pg_enum
from src.db.session import Base, CreatedAtMixin, uuid_pk


class AudioJob(CreatedAtMixin, Base):
    """1 lần upload mp3 = 1 job; `status` cập nhật dần để FE hiển thị tiến trình."""

    __tablename__ = "audio_jobs"
    __table_args__ = (
        Index(
            "ix_audio_jobs_user_created",
            "user_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    title: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    status: Mapped[AudioJobStatus] = mapped_column(
        pg_enum(
            AudioJobStatus,
            "audio_job_status",
        ),
        nullable=False,
        default=AudioJobStatus.PENDING,
    )

    source_object_key: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    file_size_bytes: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    duration_sec: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    summary_text: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    highlight_object_key: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Mô tả bước đang chạy để FE hiện tiến trình thật, vd "nhận dạng giọng nói (3/8)".
    # `status` chỉ có 4 giá trị thô — cột này bổ sung chi tiết trong lúc status=processing.
    # Cột này CÓ THẬT trên Neon (migration c5d8f2b16e07) — merge giao diện làm rớt mất khỏi
    # model Python, không phải khỏi DB. Phát hiện qua: `job.progress_stage = "..."` không lỗi
    # (Python cho set attribute tuỳ ý lên object thường) nhưng KHÔNG BAO GIỜ được lưu xuống DB.
    progress_stage: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ID của job bên RQ (Redis). Nối HAI NGUỒN SỰ THẬT lại với nhau: `status` nằm ở
    # Postgres, còn "job còn sống hay đã chết" chỉ Redis mới biết. Không có cột này thì
    # worker bị SIGKILL là `status` kẹt `processing` vĩnh viễn — đúng con bug cũ thời
    # BackgroundTasks, RQ KHÔNG tự chữa (xem docs/architecture/11 §5).
    # NULL khi: job vừa upload chưa chạy lần nào, hoặc chạy bằng scripts/process_audio_jobs.py.
    rq_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Tiến độ 0-100 của HAI việc chạy SONG SONG, nên phải tách hai cột chứ không gộp
    # một thanh: STT chạy trên GPU Modal (~0.05x thời gian thật) còn diarization chạy
    # CPU máy local (chậm hơn nhiều lần). Gộp lại thành một số thì thanh sẽ nhảy vọt
    # lên gần đầy rồi đứng im rất lâu — nhìn y như bị treo.
    # NULL = bước đó chưa bắt đầu hoặc không chạy (vd thiếu model diarization).
    progress_stt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_diarize: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Số người nói user chọn lúc bấm "Chuyển thành văn bản".
    # NULL = để sherpa tự ước lượng; 1–20 = ép FastClustering.num_clusters.
    num_speakers: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Bật khi user chọn "Tạo hợp đồng/biên bản" cho job này (xem
    # docs/planning/contract_autofill_plan.md §0/§2.2). Chỉ job này bị chặn tóm tắt (409) khi
    # còn `TranscriptSegment.needs_review=True` — job thường không đổi hành vi.
    for_contract: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    # Quyết định JOB-level của người dùng khi transcript không có metadata confidence.
    # Không dùng `TranscriptSegment.needs_review` và không giả mạo giá trị confidence.
    stt_confidence_bypassed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    # Danh sách tên riêng/mã/thuật ngữ do user cung cấp để bias PhoWhisper.
    # Giới hạn 180 ký tự / 6 cụm ở API và thêm lần nữa trước khi gửi tới model.
    stt_hotwords: Mapped[str | None] = mapped_column(Text, nullable=True)

    segments: Mapped[list["TranscriptSegment"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
    )

    highlights: Mapped[list["AudioHighlight"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
    )

    summary_items: Mapped[list["SummaryItem"]] = relationship(  # noqa: F821
        back_populates="job",
        cascade="all, delete-orphan",
    )


# Giá trị hợp lệ của `TranscriptSegment.text_cleaned_by`. Để hằng số ở đây, cạnh cột, thay
# vì rải chuỗi "curator"/"human" khắp service — gõ sai một chữ là mất màu vàng trong im lặng.
TEXT_CLEANED_BY_CURATOR = "curator"
TEXT_CLEANED_BY_HUMAN = "human"


class TranscriptSegment(Base):
    """Transcript của từng đoạn ~10–15 phút (chia nhỏ để giảm tải RAM / chạy song song)."""

    __tablename__ = "transcript_segments"
    __table_args__ = (
        Index("ix_transcript_segments_job_chunk", "job_id", "chunk_index"),
        Index("ix_transcript_segments_meeting", "meeting_id", "start_ms"),
        # Một đoạn transcript phải thuộc về ĐÚNG MỘT nguồn: file MP3 hoặc cuộc họp.
        # DB tự chặn 2 lỗi: đoạn không thuộc về gì cả, và đoạn thuộc về cả hai.
        CheckConstraint(
            "(job_id IS NOT NULL) <> (meeting_id IS NOT NULL)",
            name="ck_transcript_segments_one_source",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    # Đúng một trong hai có giá trị (xem CheckConstraint bên trên):
    #   job_id     -> Tóm tắt MP3 (module 5.1)
    #   meeting_id -> Cuộc họp trực tuyến (module 5.4)
    # Nhờ vậy Curator/Analyst/Critic và bảng `citations` chỉ đọc MỘT bảng, không phải rẽ nhánh.
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("audio_jobs.id", ondelete="CASCADE"), nullable=True
    )
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=True
    )
    # Thứ tự đoạn khi chia nhỏ file MP3. Cuộc họp realtime không chia chunk -> NULL.
    chunk_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)  # mốc trong file gốc
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text_raw: Mapped[str | None] = mapped_column(Text, nullable=True)  # PhoWhisper trả về
    # sau bước LLM hậu xử lý (sửa lỗi giọng địa phương)
    text_cleaned: Mapped[str | None] = mapped_column(Text, nullable=True)
    # AI hay NGƯỜI viết ra `text_cleaned`? Hai đường ghi vào CÙNG một cột (Curator ở
    # `agents/nodes/curator.py`, người dùng ở `voice_service.update_transcript`), nên nếu
    # không có cột này thì "text_raw != text_cleaned" là bằng chứng DUY NHẤT còn lại — và
    # nó nói dối: bản người dùng tự gõ cũng khác text_raw, và UI sẽ tô vàng nó thành
    # "Curator sửa". Màu VÀNG phải có nghĩa CHÍNH XÁC là "AI Curator đã đổi chữ này".
    #
    # NULL = chưa có bản sạch, HOẶC dòng cũ tạo trước cột này (không suy đoán ngược được —
    # xem migration). NULL thì KHÔNG tô vàng: thà mất một nhãn còn hơn gán sai tác giả.
    text_cleaned_by: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # ---- Nhãn người nói ----
    # Tóm tắt từ file MP3 (module 5.1): luôn NULL — 1 luồng audio trộn sẵn, không tách được ai nói.
    # Cuộc họp của hệ thống (module 5.4): điền từ participant track của LiveKit, mỗi người 1 track
    # riêng nên biết chắc chắn, không phải đoán bằng speaker diarization.
    speaker_label: Mapped[str | None] = mapped_column(String(255), nullable=True)  # tên hiển thị
    # Chỉ có khi người nói là user trong hệ thống → dùng cho cá nhân hoá / gán việc sau này
    speaker_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Danh tính giọng nói xuyên-file, khác `speaker_user_id` (chỉ có khi người nói TỰ đăng
    # nhập hệ thống). Gán bởi VoiceprintMatcher khi thư ký đặt tên — xem
    # `src/services/voiceprint_service.py`. NULL = chưa từng đặt tên, hoặc trích embedding
    # thất bại lúc đặt tên (không chặn việc đổi `speaker_label` hiển thị).
    speaker_person_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("persons.id", ondelete="SET NULL"), nullable=True
    )

    # A model suggestion has no human-confirmed authority. Keep it separate so refetch/rematching
    # can never silently overwrite `speaker_person_id` or a manually entered speaker name.
    speaker_suggested_person_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("persons.id", ondelete="SET NULL"), nullable=True
    )
    speaker_match_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # ---- HITL #1 (STT confidence, tính năng hợp đồng) ----
    # NULL = job cũ trước khi có cột này (transcribe trước khi tính năng ra mắt), hoặc nguồn
    # không phải audio_job — không cần backfill, chỉ là không có badge độ tin cậy trên FE.
    # Xem `src/services/confidence_scorer.py`.
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # True = đoạn dưới ngưỡng tin cậy, cần người dùng xác nhận/sửa trước khi tóm tắt (chỉ
    # chặn thật khi `AudioJob.for_contract=True`, xem `POST /voice/jobs/{id}/summarize`).
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # Từng từ kèm xác suất: `[{"text": "...", "start_ms": 1200, "end_ms": 1450, "p": 0.03}]`.
    # Để tô đỏ ĐÚNG chữ máy nghe sai thay vì tô cả đoạn — đoạn trung bình 87 từ, dài nhất
    # 397 từ, nên một nhãn "0%" cho cả đoạn gần như không giúp được gì khi soát lại.
    # NULL = transcribe trước khi có cột này, hoặc nhánh fallback không có xác suất từ.
    words: Mapped[list | None] = mapped_column(
        JSONB().with_variant(JSON(), "sqlite"), nullable=True
    )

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
