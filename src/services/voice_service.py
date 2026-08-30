"""Business logic cho module upload file audio/video."""

import re
import uuid
from io import BytesIO
from pathlib import Path

from rq.command import send_stop_job_command
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from sqlalchemy import delete, func, select, update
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
    TEXT_CLEANED_BY_HUMAN,
    AudioHighlight,
    AudioJob,
    Citation,
    Fact,
    Person,
    SummaryItem,
    TranscriptSegment,
)
from src.models.operation import OperationSourceType
from src.models.voice import (
    AudioJobResponse,
    AudioPlaybackUrlResponse,
    CitationItem,
    HighlightItem,
    JobSummaryResponse,
    PersonCandidateItem,
    SpeakerAssignmentResult,
    SummaryItemResponse,
    TranscriptEditRequest,
    TranscriptResponse,
    TranscriptSegmentItem,
)
from src.queue import get_redis
from src.services import job_progress
from src.services.curator_diff import (
    build_correction_spans,
    is_curator_authored,
    is_curator_unresolved,
)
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
    # Tiến độ sống trong Redis lúc job chạy (ghi ~0,69ms thay vì ~958ms qua Postgres —
    # xem src/services/job_progress.py). Redis chết hoặc job đã xong thì rơi về cột DB.
    pt_stt, pt_diarize = job.progress_stt, job.progress_diarize
    tu_redis = job_progress.doc(job.id)
    if tu_redis is not None:
        pt_stt, pt_diarize = tu_redis

    from src.services.operation_service import get_current_source_operation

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
        progress_stt=pt_stt,
        progress_diarize=pt_diarize,
        num_speakers=job.num_speakers,
        for_contract=job.for_contract,
        stt_confidence_bypassed=job.stt_confidence_bypassed,
        stt_hotwords=job.stt_hotwords,
        active_operation=get_current_source_operation(OperationSourceType.AUDIO_JOB, job.id),
    )


def create_audio_job(
    db: Session,
    user_id: uuid.UUID,
    *,
    file_data: bytes,
    filename: str,
    content_type: str,
    title: str | None = None,
    for_contract: bool = False,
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
            for_contract=for_contract,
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


def _do_curator_viet(row: TranscriptSegment) -> bool:
    """Xem `curator_diff.is_curator_authored` — định nghĩa dùng chung với màn họp."""
    return is_curator_authored(row.text_raw, row.text_cleaned, row.text_cleaned_by)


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

    suggested_ids = {
        row.speaker_suggested_person_id
        for row in rows
        if row.speaker_suggested_person_id is not None
    }
    suggested_people = (
        {person.id: person for person in db.scalars(select(Person).where(Person.id.in_(suggested_ids)))}
        if suggested_ids
        else {}
    )
    high_threshold = get_settings().voiceprint_high_threshold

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
            suggested_person_id=row.speaker_suggested_person_id,
            suggested_name=(
                suggested_people[row.speaker_suggested_person_id].full_name
                if row.speaker_suggested_person_id in suggested_people
                else None
            ),
            speaker_match_confidence=row.speaker_match_confidence,
            speaker_match_status=(
                "high_confidence"
                if row.speaker_match_confidence is not None
                and row.speaker_match_confidence >= high_threshold
                else "review"
                if row.speaker_match_confidence is not None
                else None
            ),
            confidence=row.confidence,
            needs_review=row.needs_review,
            words=row.words,
            text_raw=row.text_raw,
            # Căn RAW ↔ CLEANED TẠI LÚC ĐỌC, không lưu thêm cột: phép căn là tất định và
            # mọi đầu vào (`text_raw`, `text_cleaned`, `words`) đều đã có sẵn trong DB.
            # Nhờ vậy không cần migration, và bản ghi cũ (thiếu `text_cleaned`) tự nhận
            # `curator_spans=None` rồi rơi về đúng cách hiển thị cũ.
            # VÀNG = "AI Curator đổi chữ này", KHÔNG phải "cleaned khác raw". Bản người
            # dùng tự gõ cũng khác raw; provenance là thứ duy nhất tách được hai ca đó.
            # NULL (dòng lịch sử, không rõ tác giả) -> không tô vàng, chỉ hiển thị bình thường.
            curator_called=_do_curator_viet(row),
            curator_unresolved=is_curator_unresolved(
                row.text_raw, row.text_cleaned, row.text_cleaned_by
            ),
            text_cleaned_by=row.text_cleaned_by,
            curator_spans=(
                build_correction_spans(
                    row.text_raw or "",
                    row.text_cleaned,
                    row.words,
                    segment_start_ms=row.start_ms,
                    segment_end_ms=row.end_ms,
                )
                if _do_curator_viet(row)
                else None
            ),
        )
        for row in rows
    ]

    tong_doan, so_doan_do_duoc, _ = thong_ke_do_tin_cay(db, job.id)

    return TranscriptResponse(
        job_id=job.id,
        title=job.title,
        duration_sec=job.duration_sec,
        segments=segments,
        confidence_coverage=(so_doan_do_duoc / tong_doan if tong_doan else 0.0),
        confidence_threshold=get_settings().stt_confidence_threshold,
        full_text=" ".join(
            s.text for s in segments if s.text
        ),
    )


def refresh_speaker_suggestions(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> TranscriptResponse:
    """Best-effort lazy matching for transcripts completed before this feature existed."""
    job = _lay_job_cua_toi(db, user_id, job_id)
    anonymous_without_suggestion = db.scalar(
        select(TranscriptSegment.id)
        .where(
            TranscriptSegment.job_id == job.id,
            TranscriptSegment.speaker_label.ilike("speaker%"),
            TranscriptSegment.speaker_suggested_person_id.is_(None),
        )
        .limit(1)
    )
    if anonymous_without_suggestion is None:
        return get_transcript(db, user_id, job.id)

    # Avoid downloading the source if this user has no confirmed/reviewable voice profile.
    from src.services.voiceprint_service import _nguon_person_thuoc_ve_user

    has_profile = db.scalar(
        _nguon_person_thuoc_ve_user(db, user_id)
        .where(Person.embedding.is_not(None))
        .limit(1)
    )
    if has_profile is None:
        return get_transcript(db, user_id, job.id)

    pcm = _thu_tai_pcm_goc(job)
    if pcm is not None:
        try:
            from src.services.speaker_identity_service import suggest_identities_from_pcm

            suggest_identities_from_pcm(db, user_id, job.id, pcm)
            db.commit()
        except Exception:
            logger.warning(
                "Lazy speaker matching thất bại cho job=%s; giữ nhãn ẩn danh",
                job.id,
                exc_info=True,
            )
            db.rollback()

    return get_transcript(db, user_id, job.id)


def set_for_contract(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    for_contract: bool,
) -> AudioJobResponse:
    """Bật/tắt cờ "dùng cho hợp đồng" — chỉ job này bị chặn tóm tắt (409) khi còn đoạn
    `needs_review=True` (xem `co_doan_can_xem_lai` + `POST /jobs/{id}/summarize`)."""
    job = _lay_job_cua_toi(db, user_id, job_id)
    job.for_contract = for_contract
    db.commit()
    db.refresh(job)
    return _to_response(job)


def co_doan_can_xem_lai(db: Session, job_id: uuid.UUID) -> bool:
    """True nếu job còn ÍT NHẤT MỘT `TranscriptSegment.needs_review=True` — dùng để chặn
    `POST /jobs/{id}/summarize` khi `job.for_contract=True` (HITL #1)."""
    return bool(
        db.scalar(
            select(TranscriptSegment.id)
            .where(
                TranscriptSegment.job_id == job_id,
                TranscriptSegment.needs_review.is_(True),
            )
            .limit(1)
        )
    )


def thong_ke_do_tin_cay(db: Session, job_id: uuid.UUID) -> tuple[int, int, int]:
    """Trả (tổng đoạn, đo được confidence, cần xem lại) bằng một aggregate query."""
    row = db.execute(
        select(
            func.count(TranscriptSegment.id),
            func.count(TranscriptSegment.confidence),
            func.count(TranscriptSegment.id).filter(
                TranscriptSegment.needs_review.is_(True)
            ),
        ).where(TranscriptSegment.job_id == job_id)
    ).one()
    return int(row[0]), int(row[1]), int(row[2])


def bo_qua_do_tin_cay_stt(
    db: Session, user_id: uuid.UUID, job_id: uuid.UUID
) -> AudioJobResponse:
    """Ghi nhận người dùng chấp nhận transcript không có confidence ở cấp job."""
    job = _lay_job_cua_toi(db, user_id, job_id)
    tong_doan, so_doan_do_duoc, _ = thong_ke_do_tin_cay(db, job.id)
    if tong_doan == 0:
        raise BadRequestError("Transcript chưa có dữ liệu để kiểm tra")
    if so_doan_do_duoc > 0:
        raise BadRequestError(
            "Transcript đã có dữ liệu độ tin cậy; hãy xác nhận các đoạn bị cảnh báo"
        )

    job.stt_confidence_bypassed = True
    db.commit()
    return get_job(db, user_id, job.id)


def xac_nhan_het_doan_can_xem_lai(
    db: Session, user_id: uuid.UUID, job_id: uuid.UUID
) -> int:
    """Lối thoát hiểm HITL #1 (kế hoạch §2.2): hạ cờ `needs_review` cho MỌI đoạn còn lại.

    Vì sao PHẢI có, không phải tiện tay thêm: ASR không bao giờ đạt 100%, luôn còn vài đoạn
    dưới ngưỡng dù người dùng đã đọc và thấy chúng vẫn đúng (nhất là tên riêng/từ tiếng Anh).
    Không có nút này thì cổng 409 khoá bước tóm tắt vĩnh viễn.

    KHÔNG đụng `text_cleaned`: đây là "tôi đã xem và chấp nhận nguyên văn", không phải sửa nội
    dung. Trả về số đoạn vừa hạ cờ để tầng API/FE nói rõ vừa xác nhận bao nhiêu đoạn.
    """
    job = _lay_job_cua_toi(db, user_id, job_id)
    ket_qua = db.execute(
        update(TranscriptSegment)
        .where(
            TranscriptSegment.job_id == job.id,
            TranscriptSegment.needs_review.is_(True),
        )
        .values(needs_review=False)
    )
    db.commit()
    return int(ket_qua.rowcount or 0)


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
      2. Đổi tên người nói — LUÔN ghi đè `speaker_label` cho mọi đoạn cùng job mang đúng
         nhãn thô đó (hiển thị không phụ thuộc bước dưới). Đồng thời THỬ nối vân giọng
         (`voiceprint_service.VoiceprintMatcher`) để nhớ danh tính XUYÊN FILE — trích embedding
         từ chính đoạn audio vừa đặt tên, so với person đã biết CỦA USER NÀY, tự gán nếu đủ
         giống hoặc tạo person mới. Nối vân giọng có thể thất bại (thiếu model, lỗi tải R2,
         đoạn quá ngắn) — khi đó CHỈ đổi tên hiển thị như trước, không chặn request.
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
            # Hạ `needs_review` NGAY khi người dùng sửa đoạn đó: chính hành động sửa LÀ sự
            # xác nhận của con người (HITL #1), không cần thao tác thứ hai.
            #
            # Thiếu dòng này là bug khoá chết đã đo được: cổng 409 chặn tóm tắt khi còn đoạn
            # `needs_review=True`, người dùng sửa đoạn xong cờ vẫn `True` -> chặn tiếp ->
            # KHÔNG BAO GIỜ thoát được. Kế hoạch §2.2 đã cảnh báo đúng ca này ("ASR không bao
            # giờ đạt 100% — không có lối thoát thì nút bị khoá vĩnh viễn") nhưng bản PR1 chỉ
            # xây cái khoá mà quên cái chìa.
            db.execute(
                update(TranscriptSegment)
                .where(TranscriptSegment.id == s.id)
                .values(
                    text_cleaned=noi_dung or None,
                    # NGƯỜI viết dòng này, không phải Curator. Đây là thứ chặn UI tô vàng
                    # chữ người dùng vừa gõ rồi chú thích "Đã được Curator sửa từ ...", và
                    # cũng là thứ chặn Curator chạy đè lên bản sửa tay ở lượt sau.
                    text_cleaned_by=TEXT_CLEANED_BY_HUMAN if noi_dung else None,
                    needs_review=False,
                )
            )

    speaker_assignments = (
        _dat_ten_nguoi_noi(db, user_id, job, edit.speaker_names) if edit.speaker_names else []
    )

    db.commit()
    ket_qua = get_transcript(db, user_id, job_id)
    ket_qua.speaker_assignments = speaker_assignments
    return ket_qua


def _dat_ten_nguoi_noi(
    db: Session, user_id: uuid.UUID, job: AudioJob, speaker_names: dict[str, str]
) -> list[SpeakerAssignmentResult]:
    """Đổi `speaker_label` cho mọi nhãn hợp lệ + thử nối vân giọng cho từng nhãn.

    Tải/giải mã audio gốc ĐÚNG MỘT LẦN cho cả request (có thể đặt nhiều tên trong 1 lần PUT),
    dùng lại cho mọi nhãn — tránh tải lại R2 mỗi vòng lặp.
    """
    ten_hop_le = {
        nhan.strip(): ten.strip()
        for nhan, ten in speaker_names.items()
        if nhan.strip() and ten.strip()
    }
    if not ten_hop_le:
        return []

    pcm = _thu_tai_pcm_goc(job)
    ket_qua: list[SpeakerAssignmentResult] = []

    for nhan_tho, ten in ten_hop_le.items():
        segs = list(
            db.scalars(
                select(TranscriptSegment).where(
                    TranscriptSegment.job_id == job.id,
                    TranscriptSegment.speaker_label == nhan_tho,
                )
            )
        )
        if not segs:
            continue

        gan = _thu_noi_van_giong(db, user_id, pcm, segs, ten) if pcm is not None else None

        # Human input is authoritative; never retain a stale automatic suggestion/candidate.
        gia_tri_cap_nhat = {
            "speaker_label": ten,
            "speaker_person_id": None,
            "speaker_suggested_person_id": None,
            "speaker_match_confidence": None,
        }
        if gan is not None:
            gia_tri_cap_nhat["speaker_person_id"] = gan.person.id

        db.execute(
            update(TranscriptSegment)
            .where(TranscriptSegment.job_id == job.id, TranscriptSegment.speaker_label == nhan_tho)
            .values(**gia_tri_cap_nhat)
        )

        if gan is not None:
            ket_qua.append(
                SpeakerAssignmentResult(
                    speaker_label=nhan_tho,
                    assigned_person_id=gan.person.id,
                    assigned_name=gan.person.full_name,
                    auto_assigned=gan.auto_assigned,
                    candidates=[
                        PersonCandidateItem(
                            person_id=c.person_id, full_name=c.full_name, similarity=c.similarity
                        )
                        for c in gan.candidates
                    ],
                )
            )

    return ket_qua


def _thu_tai_pcm_goc(job: AudioJob):
    """Tải + giải mã audio gốc về PCM 16kHz mono — `None` nếu bất kỳ bước nào thất bại.

    Import muộn (trong hàm), cùng lý do `audio_pipeline_service._chay_stt`: `faster_whisper`
    kéo theo torch/numpy, không nạp lúc `endpoints/voice.py` import module này.
    """
    from src.services.speaker_embedding import mo_hinh_san_sang

    if not mo_hinh_san_sang():
        return None

    import os
    import tempfile

    from faster_whisper.audio import decode_audio

    tmp_path: str | None = None
    try:
        raw = get_storage_service().download_file(job.source_object_key)
        suffix = Path(job.source_object_key).suffix or ".mp3"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(raw)
            tmp_path = f.name
        return decode_audio(tmp_path, sampling_rate=16000)
    except Exception:
        logger.warning(
            "Không tải/giải mã được audio gốc để nối vân giọng job_id=%s — chỉ đổi tên hiển thị",
            job.id,
            exc_info=True,
        )
        return None
    finally:
        if tmp_path:
            os.unlink(tmp_path)


def _thu_noi_van_giong(
    db: Session, user_id: uuid.UUID, pcm, segs: list[TranscriptSegment], ten: str
):
    """Ghép PCM của các đoạn cùng nhãn, trích embedding, gọi `VoiceprintMatcher.gan_nhan`.

    Trả `None` nếu bất kỳ bước nào lỗi (model thiếu, đoạn quá ngắn, DB ghi embedding lỗi...) —
    lỗi kỹ thuật ở đây KHÔNG được chặn việc đổi tên hiển thị, chỉ mất phần "nhớ danh tính
    xuyên file". `VoiceprintMatcher` tự `flush()` (để có `person.id` ngay) — nếu flush đó lỗi,
    session sẽ rơi vào trạng thái "pending rollback" và làm hỏng LUÔN các UPDATE nội dung
    text hợp lệ khác trong cùng request nếu không cô lập. Bọc trong SAVEPOINT
    (`begin_nested`) để một lỗi ở đây chỉ cuốn theo đúng phần việc của nó.
    """
    try:
        import numpy as np

        from src.services.speaker_embedding import SpeakerEmbeddingExtractor
        from src.services.voiceprint_service import VoiceprintMatcher

        sample_rate = 16000
        cac_doan = [
            pcm[int(s.start_ms / 1000 * sample_rate) : int(s.end_ms / 1000 * sample_rate)]
            for s in segs
        ]
        ghep = np.concatenate(cac_doan) if cac_doan else np.array([], dtype=np.float32)

        embedding = SpeakerEmbeddingExtractor().trich_embedding(ghep, sample_rate)
        with db.begin_nested():
            return VoiceprintMatcher(db, user_id).gan_nhan(embedding=embedding, ten_nguoi_dung_go=ten)
    except Exception:
        logger.warning("Trích vân giọng thất bại — chỉ đổi tên hiển thị", exc_info=True)
        return None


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
