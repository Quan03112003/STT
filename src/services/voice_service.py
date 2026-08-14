"""Business logic cho module upload file audio/video."""

import re
import uuid
from io import BytesIO
from pathlib import Path

from sqlalchemy import delete, select, update
from rq.command import send_stop_job_command
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus

from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import (
    BadRequestError,
    ExternalServiceError,
    NotFoundError,
)
from src.core.logging import get_logger
from src.db.enums import AudioJobStatus, CitationSourceType, ClaimType
from src.db.models import (
    AudioHighlight,
    AudioJob,
    Citation,
    Fact,
    SummaryItem,
    TranscriptSegment,
)
from src.models.voice import (
    AudioJobResponse,
    AudioPlaybackUrlResponse,
    CitationItem,
    HighlightItem,
    JobSummaryResponse,
    SummaryItemResponse,
    TranscriptEditRequest,
    TranscriptResponse,
    TranscriptSegmentItem,
)
from src.queue import get_redis
from src.services.job_status_service import doi_chieu_voi_rq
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


def _to_response(
    job: AudioJob,
    *,
    has_transcript: bool = False,
    has_summary: bool = False,
) -> AudioJobResponse:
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
        progress_stage=job.progress_stage,
        has_transcript=has_transcript,
        has_summary=has_summary,
        progress_stt=job.progress_stt,
        progress_diarize=job.progress_diarize,
        num_speakers=job.num_speakers,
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


# ---------------------------------------------------------------------------
# Đọc kết quả cho frontend
# ---------------------------------------------------------------------------


def _co_transcript(job_id: uuid.UUID):
    return (
        select(TranscriptSegment.id)
        .where(TranscriptSegment.job_id == job_id)
        .exists()
    )


def _co_tom_tat(job_id: uuid.UUID):
    return (
        select(SummaryItem.id)
        .where(SummaryItem.job_id == job_id)
        .exists()
    )


def get_job(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> AudioJobResponse:
    """Trả 1 job kèm 2 cờ has_transcript/has_summary — frontend poll hàm này."""

    job = _lay_job_cua_toi(db, user_id, job_id)

    # Sửa job kẹt `processing` do worker chết — đây là chỗ DUY NHẤT phát hiện được,
    # vì không có tiến trình nào quét định kỳ. Xem `job_status_service`.
    doi_chieu_voi_rq(db, job)

    return _to_response(
        job,
        has_transcript=bool(
            db.scalar(select(_co_transcript(job.id)))
        ),
        has_summary=bool(
            db.scalar(select(_co_tom_tat(job.id)))
        ),
    )


def list_jobs(
    db: Session,
    user_id: uuid.UUID,
    limit: int = 50,
) -> list[AudioJobResponse]:
    """Danh sách job của user, mới nhất trước.

    Hai cờ has_* lấy bằng EXISTS ngay trong câu SELECT chính, không đếm rời từng job —
    danh sách 50 dòng mà đếm rời là 100 query thừa.
    """

    rows = db.execute(
        select(
            AudioJob,
            _co_transcript(AudioJob.id),
            _co_tom_tat(AudioJob.id),
        )
        .where(AudioJob.user_id == user_id)
        .order_by(AudioJob.created_at.desc())
        .limit(limit)
    ).all()

    # Màn danh sách cũng phải sửa job kẹt — người dùng hay F5 ở đây trước khi mở chi tiết.
    # Chỉ job `processing` mới chạm Redis (hàm tự lọc), nên gần như luôn là 0 lần gọi.
    for job, _, _ in rows:
        doi_chieu_voi_rq(db, job)

    return [
        _to_response(
            job,
            has_transcript=bool(co_tr),
            has_summary=bool(co_tt),
        )
        for job, co_tr, co_tt in rows
    ]


def get_transcript(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> TranscriptResponse:
    """Transcript đã lưu sau bước voice-to-text."""

    job = _lay_job_cua_toi(db, user_id, job_id)

    rows = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.job_id == job.id)
        .order_by(
            TranscriptSegment.start_ms,
            TranscriptSegment.id,
        )
    ).all()

    segments = [
        TranscriptSegmentItem(
            id=row.id,
            start_ms=row.start_ms,
            end_ms=row.end_ms,
            # Curator ghi vào text_cleaned; chưa tóm tắt thì cột này còn NULL.
            text=(
                row.text_cleaned
                or row.text_raw
                or ""
            ),
            speaker_label=row.speaker_label,
        )
        for row in rows
    ]

    return TranscriptResponse(
        job_id=job.id,
        title=job.title,
        duration_sec=job.duration_sec,
        segments=segments,
        full_text=" ".join(
            s.text for s in segments if s.text
        ),
    )


def update_transcript(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    edit: TranscriptEditRequest,
) -> TranscriptResponse:
    """Áp sửa tay của người dùng: nội dung câu chữ + tên thật cho từng người nói.

    Hai việc độc lập, cùng chạy trong một request:
      1. Sửa nội dung — ghi vào `text_cleaned`, KHÔNG đụng `text_raw` (bản PhoWhisper gốc
         phải giữ nguyên làm nguồn đối chiếu, xoá là mất luôn bằng chứng transcript thật).
      2. Đổi tên người nói — nhãn thô (`SPEAKER_01`) chỉ tồn tại trong phạm vi MỘT file
         audio (do sherpa tự đánh số cụm giọng), nên đổi tên là ghi đè LUÔN vào
         `speaker_label` cho mọi đoạn cùng job mang đúng nhãn đó — không phải một bảng
         ánh xạ riêng, vì Phase 1 chưa có việc "nhận lại người cũ ở file khác" (đó là §2
         trong docs/architecture/11-han-che-va-huong-mo-rong.md, chưa làm).
    """
    job = _lay_job_cua_toi(db, user_id, job_id)

    if edit.segments:
        # Chặn sửa vào đoạn của job khác: id trong payload phải khớp job_id thật.
        ma_hop_le = set(
            db.scalars(
                select(TranscriptSegment.id).where(
                    TranscriptSegment.job_id == job.id,
                    TranscriptSegment.id.in_([s.id for s in edit.segments]),
                )
            ).all()
        )
        for s in edit.segments:
            if s.id not in ma_hop_le:
                continue  # id lạ/của job khác — bỏ qua thay vì báo lỗi cả request
            noi_dung = s.text.strip()
            db.execute(
                update(TranscriptSegment)
                .where(TranscriptSegment.id == s.id)
                .values(text_cleaned=noi_dung or None)
            )

    for nhan_tho, ten_that in edit.speaker_names.items():
        ten = ten_that.strip()
        if not nhan_tho.strip() or not ten:
            continue
        db.execute(
            update(TranscriptSegment)
            .where(
                TranscriptSegment.job_id == job.id,
                TranscriptSegment.speaker_label == nhan_tho,
            )
            .values(speaker_label=ten)
        )

    db.commit()
    return get_transcript(db, user_id, job_id)


def get_playback_url(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> AudioPlaybackUrlResponse:
    """URL tạm để phát trực tiếp file gốc — dùng khi người dùng cần NGHE để nhận ra
    SPEAKER_0x là ai, thay vì chỉ đoán qua chữ."""
    job = _lay_job_cua_toi(db, user_id, job_id)
    settings = get_settings()

    try:
        url = get_storage_service().create_download_url(job.source_object_key)
    except StorageError as exc:
        raise ExternalServiceError("Không tạo được đường phát audio") from exc

    return AudioPlaybackUrlResponse(
        url=url,
        expires_in=settings.r2_presigned_url_expire_seconds,
    )


def get_summary(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> JobSummaryResponse:
    """Bản tóm tắt + trích dẫn + mốc highlight sau khi 4 agent chạy xong."""

    job = _lay_job_cua_toi(db, user_id, job_id)

    items = db.scalars(
        select(SummaryItem)
        .where(SummaryItem.job_id == job.id)
        .order_by(SummaryItem.order_index)
    ).all()

    # Gom trích dẫn của TẤT CẢ ý trong 1 query rồi mới nhóm lại — tránh N+1.
    trich_dan: dict[uuid.UUID, list[CitationItem]] = {}

    if items:
        rows = db.scalars(
            select(Citation)
            .where(
                Citation.claim_type == ClaimType.SUMMARY_ITEM,
                Citation.claim_id.in_(
                    [i.id for i in items]
                ),
            )
            .order_by(Citation.start_ms)
        ).all()

        # Lời nói gốc của các đoạn được trích — lấy một lượt, cùng lý do tránh N+1 ở trên.
        # `citations.source_id` trỏ sang `transcript_segments` khi source_type =
        # TRANSCRIPT_SEGMENT; loại khác (nếu sau này có) thì bỏ qua, để text_raw = None.
        id_doan = {
            r.source_id
            for r in rows
            if r.source_type == CitationSourceType.TRANSCRIPT_SEGMENT and r.source_id
        }
        goc_theo_doan: dict[uuid.UUID, str | None] = {}
        if id_doan:
            goc_theo_doan = {
                sid: raw
                for sid, raw in db.execute(
                    select(TranscriptSegment.id, TranscriptSegment.text_raw).where(
                        TranscriptSegment.id.in_(id_doan)
                    )
                ).all()
            }

        for row in rows:
            trich_dan.setdefault(
                row.claim_id,
                [],
            ).append(
                CitationItem(
                    quote=row.quote,
                    text_raw=goc_theo_doan.get(row.source_id),
                    start_ms=row.start_ms,
                    end_ms=row.end_ms,
                )
            )

    highlights = db.scalars(
        select(AudioHighlight)
        .where(AudioHighlight.job_id == job.id)
        .order_by(AudioHighlight.order_index)
    ).all()

    return JobSummaryResponse(
        job_id=job.id,
        summary_text=job.summary_text,
        items=[
            SummaryItemResponse(
                order_index=item.order_index,
                topic=item.topic,
                content=item.content,
                confidence=item.confidence,
                citations=trich_dan.get(
                    item.id,
                    [],
                ),
            )
            for item in items
        ],
        highlights=[
            HighlightItem(
                order_index=h.order_index,
                start_ms=h.start_ms,
                end_ms=h.end_ms,
                label=h.label,
            )
            for h in highlights
        ],
    )



def _dung_rq_job_neu_dang_chay(job: AudioJob) -> None:
    """Dừng/cancel RQ job trước khi xóa audio_job.

    - started: gửi lệnh stop cho worker đang thực thi.
    - queued/deferred/scheduled/created: cancel để worker không chạy nữa.
    - finished/failed/stopped/canceled hoặc job đã mất khỏi Redis: không cần làm gì.
    """
    if not job.rq_job_id:
        return

    redis_conn = get_redis()

    try:
        rq_job = Job.fetch(
            job.rq_job_id,
            connection=redis_conn,
        )
    except NoSuchJobError:
        return

    status_rq = rq_job.get_status(refresh=True)

    if status_rq == JobStatus.STARTED:
        # RQ sẽ dừng work-horse đang chạy và chuyển job sang stopped/failed registry.
        send_stop_job_command(
            redis_conn,
            job.rq_job_id,
        )
        return

    if status_rq in {
        JobStatus.QUEUED,
        JobStatus.DEFERRED,
        JobStatus.SCHEDULED,
        JobStatus.CREATED,
    }:
        rq_job.cancel()
        return


def delete_audio_job(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> None:
    """Xóa file Voice kể cả khi đang processing.

    Nếu job đang nằm trong RQ hoặc đang được worker thực thi, backend dừng/cancel job
    trước rồi mới xóa file R2 và dữ liệu DB. Nhờ đó user có thể dọn các job bị kẹt
    ``processing`` mà không phải chờ pipeline hoàn tất.
    """
    job = _lay_job_cua_toi(
        db,
        user_id,
        job_id,
    )

    try:
        _dung_rq_job_neu_dang_chay(job)
    except Exception as exc:
        # Không xóa DB/R2 nếu không chắc đã dừng được worker: nếu worker vẫn chạy,
        # nó có thể ghi transcript lại sau khi record đã bị xóa.
        raise ExternalServiceError(
            "Không thể dừng tiến trình xử lý nền. Hãy thử lại sau vài giây."
        ) from exc

    # citations dùng quan hệ đa hình nên không có FK cascade; phải xóa thủ công.
    ma_y = select(SummaryItem.id).where(
        SummaryItem.job_id == job.id
    )
    ma_doan = select(TranscriptSegment.id).where(
        TranscriptSegment.job_id == job.id
    )

    db.execute(
        delete(Citation).where(
            Citation.claim_type == ClaimType.SUMMARY_ITEM,
            Citation.claim_id.in_(ma_y),
        )
    )
    db.execute(
        delete(Citation).where(
            Citation.source_type == CitationSourceType.TRANSCRIPT_SEGMENT,
            Citation.source_id.in_(ma_doan),
        )
    )

    db.execute(
        delete(Fact).where(
            Fact.source_type == "audio_job",
            Fact.source_id == job.id,
        )
    )

    storage = get_storage_service()

    try:
        storage.delete_file(
            job.source_object_key
        )

        if job.highlight_object_key:
            storage.delete_file(
                job.highlight_object_key
            )
    except StorageError as exc:
        db.rollback()

        raise ExternalServiceError(
            "Không thể xóa file khỏi Cloudflare R2"
        ) from exc

    db.delete(job)
    db.commit()

def _lay_job_cua_toi(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> AudioJob:
    """Lấy job và chặn user đọc job của người khác.

    Trả 404 (không phải 403) khi job thuộc người khác — nếu trả 403 thì kẻ dò ID biết
    được job đó CÓ TỒN TẠI, còn 404 thì không phân biệt được với ID bịa.
    """

    job = db.get(AudioJob, job_id)

    if job is None or job.user_id != user_id:
        raise NotFoundError(
            "Không tìm thấy audio job"
        )

    return job