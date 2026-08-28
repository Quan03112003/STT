"""API module Voice Intelligence: upload → voice-to-text → tóm tắt.

Hai bước AI được đẩy vào hàng đợi RQ và trả về 202 ngay, KHÔNG chờ xong: PhoWhisper mất vài
chục giây tới vài phút, giữ kết nối HTTP suốt thời gian đó sẽ timeout ở proxy.
Frontend gọi `GET /voice/jobs/{id}` để theo dõi `status` + `progress_stage`.

TRƯỚC ĐÂY dùng `BackgroundTasks` — chạy ngay trong tiến trình web, nên restart server là job
chết mà DB vẫn kẹt `processing` vĩnh viễn (xem `docs/architecture/11-han-che-va-huong-mo-rong.md`
§1a). Giờ worker là tiến trình riêng (`scripts/rq_worker.py`), restart web không đụng tới job.
"""

import uuid
from collections.abc import Callable

from fastapi import (
    APIRouter,
    File,
    Form,
    Query,
    UploadFile,
    status,
)
from redis.exceptions import RedisError
from rq import Retry

from src.api.deps import (
    CurrentUser,
    DbSession,
)
from src.config import get_settings
from src.core.exceptions import BadRequestError, ExternalServiceError
from src.db.enums import AudioJobStatus
from src.db.models import AudioJob
from src.models.voice import (
    AudioJobResponse,
    AudioPlaybackUrlResponse,
    ConfirmReviewsResponse,
    ForContractUpdateRequest,
    JobSummaryResponse,
    TranscriptEditRequest,
    TranscriptResponse,
)
from src.models.operation import OperationSourceType, OperationStateResponse, OperationType
from src.queue import get_queue
from src.services import voice_service
from src.services import operation_service, user_operation_service
from src.services.audio_pipeline_service import (
    summarize_job,
    transcribe_job,
)
from src.services.meeting_lexicon import resolve_meeting_hotwords

router = APIRouter(
    prefix="/voice",
    tags=["Voice"],
)


MAX_FILE_SIZE = 100 * 1024 * 1024


def _dat_vao_hang_doi(
    db: DbSession,
    job_id: uuid.UUID,
    ham: Callable[[uuid.UUID, uuid.UUID | None], None],
    operation_type: OperationType,
) -> AudioJobResponse:
    """Đẩy một bước AI vào hàng đợi RQ rồi đánh dấu job là đang xử lý.

    THỨ TỰ QUAN TRỌNG — enqueue TRƯỚC, ghi DB SAU:
    nếu ghi DB trước mà enqueue hỏng thì job kẹt `processing` với `rq_job_id` rỗng, tức
    `doi_chieu_voi_rq()` không có gì để tra và job kẹt vĩnh viễn — đúng con bug vừa sửa.
    Làm ngược lại thì trường hợp xấu nhất chỉ là worker chạy trước khi DB kịp ghi, mà worker
    tự đặt `status` của nó nên hệ thống tự lành.

    Đặt `processing` ngay tại đây (chưa đợi worker nhặt) là có chủ đích: frontend poll ngay
    sau khi bấm nút, thấy `status` cũ (`done` từ lần chạy trước) sẽ tưởng đã xong và hiện lại
    kết quả cũ. Nhãn "đang chờ trong hàng đợi" cũng đúng sự thật hơn là im lặng.
    """
    settings = get_settings()
    job = db.get(AudioJob, job_id)
    operation = operation_service.create_operation(
        operation_type=operation_type,
        source_type=OperationSourceType.AUDIO_JOB,
        source_id=job_id,
        user_id=job.user_id,
        progress_stage="đang chờ trong hàng đợi",
    )

    try:
        rq_job = get_queue().enqueue(
            ham,
            job_id,
            operation.run_id,
            job_id=f"ai-operation-{operation.run_id}",
            # Thử lại cho lỗi chớp nhoáng (mạng R2, LLM rate limit). Giãn dần 30s -> 2 phút.
            # Cần worker chạy kèm scheduler — xem scripts/rq_worker.py.
            retry=Retry(max=settings.rq_max_retry, interval=[30, 120]),
        )
    except RedisError as exc:
        operation_service.mark_failed(operation.run_id)
        raise ExternalServiceError(
            "Hàng đợi xử lý chưa sẵn sàng. Khởi động Redis bằng `docker compose up -d redis` rồi thử lại."
        ) from exc

    operation_service.attach_rq_job(operation.run_id, rq_job.id)
    job.rq_job_id = rq_job.id
    job.status = AudioJobStatus.PROCESSING
    job.progress_stage = "đang chờ trong hàng đợi"
    job.error_message = None
    db.commit()

    return voice_service.get_job(db, job.user_id, job_id)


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
        description=("Tên hiển thị. Nếu bỏ trống backend sẽ dùng tên file."),
    ),
    for_contract: bool = Form(
        default=False,
        description=(
            "Bật nếu job này sẽ dùng để tự động điền hợp đồng/biên bản — chặn "
            "summarize (409) tới khi mọi đoạn transcript được xác nhận (HITL #1). "
            "Cũng bật/tắt được sau qua PATCH .../for-contract."
        ),
    ),
) -> AudioJobResponse:
    filename = file.filename or ""

    if not filename:
        raise BadRequestError("Không xác định được tên file")

    # Chỉ đọc tối đa MAX + 1 byte để phát hiện
    # file quá dung lượng mà không đọc vô hạn.
    file_data = await file.read(MAX_FILE_SIZE + 1)

    await file.close()

    if len(file_data) > MAX_FILE_SIZE:
        raise BadRequestError("Dung lượng file không được vượt quá 100 MB")

    return voice_service.create_audio_job(
        db,
        user.id,
        file_data=file_data,
        filename=filename,
        content_type=(file.content_type or "application/octet-stream"),
        title=title,
        for_contract=for_contract,
    )


@router.patch(
    "/jobs/{job_id}/for-contract",
    response_model=AudioJobResponse,
    summary="Bật/tắt job này cho tính năng hợp đồng (chặn HITL #1 khi bật)",
)
def update_for_contract(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
    body: ForContractUpdateRequest,
) -> AudioJobResponse:
    return voice_service.set_for_contract(
        db,
        user.id,
        job_id,
        body.for_contract,
    )


@router.get(
    "/jobs",
    response_model=list[AudioJobResponse],
    summary="Danh sách file đã tải lên của tôi",
)
def list_voice_jobs(
    db: DbSession,
    user: CurrentUser,
    limit: int = 50,
) -> list[AudioJobResponse]:
    return voice_service.list_jobs(
        db,
        user.id,
        limit=min(limit, 200),
    )



@router.delete(
    "/jobs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Xóa file đã tải lên và toàn bộ dữ liệu Voice liên quan",
)
def delete_voice_job(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> None:
    voice_service.delete_audio_job(
        db,
        user.id,
        job_id,
    )


@router.get(
    "/jobs/{job_id}",
    response_model=AudioJobResponse,
    summary="Trạng thái một job (frontend poll khi đang xử lý)",
)
def get_voice_job(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> AudioJobResponse:
    return voice_service.get_job(
        db,
        user.id,
        job_id,
    )


@router.post(
    "/jobs/{job_id}/transcribe",
    response_model=AudioJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Chạy voice-to-text (PhoWhisper) cho file đã upload",
)
def start_transcribe(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
    num_speakers: int | None = Query(
        default=None,
        ge=1,
        le=20,
        description=("Số người nói trong file. Bỏ trống / null = tự nhận dạng."),
    ),
    hotwords: str | None = Query(
        default=None,
        max_length=180,
        description=(
            "Tối đa 6 tên riêng, mã dự án hoặc thuật ngữ, ngăn cách bằng dấu phẩy. Ví dụ: Bến Lức, VEC, J3-1, XL-NG51."
        ),
    ),
) -> AudioJobResponse:
    job = voice_service.get_job(
        db,
        user.id,
        job_id,
    )

    if job.status == AudioJobStatus.PROCESSING:
        raise BadRequestError("File này đang được xử lý, vui lòng đợi")

    # Lưu trước khi enqueue — worker đọc từ DB (RQ chỉ nhận job_id).
    orm = db.get(AudioJob, job_id)
    orm.num_speakers = num_speakers
    orm.stt_hotwords = resolve_meeting_hotwords(title=orm.title, explicit=hotwords)
    db.commit()

    return _dat_vao_hang_doi(
        db,
        job_id,
        transcribe_job,
        OperationType.RETRANSCRIBE,
    )


@router.get(
    "/jobs/{job_id}/transcript",
    response_model=TranscriptResponse,
    summary="Lấy transcript đã nhận dạng",
)
def get_transcript(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> TranscriptResponse:
    return voice_service.get_transcript(
        db,
        user.id,
        job_id,
    )


@router.post(
    "/jobs/{job_id}/speaker-suggestions",
    response_model=TranscriptResponse,
    summary="Đối chiếu voiceprint cho transcript đã xử lý trước đó",
)
def refresh_speaker_suggestions(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> TranscriptResponse:
    return voice_service.refresh_speaker_suggestions(db, user.id, job_id)


@router.put(
    "/jobs/{job_id}/transcript",
    response_model=TranscriptResponse,
    summary="Sửa nội dung transcript và/hoặc đặt tên cho SPEAKER_0x",
)
def update_transcript(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
    edit: TranscriptEditRequest,
) -> TranscriptResponse:
    return voice_service.update_transcript(
        db,
        user.id,
        job_id,
        edit,
    )


@router.post(
    "/jobs/{job_id}/transcript/confirm-reviews",
    response_model=ConfirmReviewsResponse,
    summary="Xác nhận hàng loạt: bỏ cờ cần-xem-lại cho mọi đoạn còn lại (lối thoát HITL #1)",
)
def confirm_transcript_reviews(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> ConfirmReviewsResponse:
    so_da_xac_nhan = voice_service.xac_nhan_het_doan_can_xem_lai(
        db,
        user.id,
        job_id,
    )
    return ConfirmReviewsResponse(
        confirmed=so_da_xac_nhan,
        remaining=0,
    )


@router.post(
    "/jobs/{job_id}/stt-confidence/bypass",
    response_model=AudioJobResponse,
    summary="Chấp nhận tiếp tục khi transcript không có metadata độ tin cậy STT",
)
def bypass_stt_confidence(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> AudioJobResponse:
    return voice_service.bo_qua_do_tin_cay_stt(db, user.id, job_id)


@router.get(
    "/jobs/{job_id}/audio-url",
    response_model=AudioPlaybackUrlResponse,
    summary="URL tạm để nghe file gốc (nhận diện SPEAKER_0x là ai)",
)
def get_audio_url(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> AudioPlaybackUrlResponse:
    return voice_service.get_playback_url(
        db,
        user.id,
        job_id,
    )


@router.post(
    "/jobs/{job_id}/summarize",
    response_model=AudioJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Chạy 4 agent tóm tắt trên transcript đã có",
)
def start_summarize(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> AudioJobResponse:
    job = voice_service.get_job(
        db,
        user.id,
        job_id,
    )

    if job.status == AudioJobStatus.PROCESSING:
        raise BadRequestError("File này đang được xử lý, vui lòng đợi")

    # Chặn ở đây thay vì để worker chạy rồi mới báo lỗi: bấm nhầm thứ tự là chuyện
    # thường, trả lỗi ngay trong response thì user sửa được liền.
    if not job.has_transcript:
        raise BadRequestError("Cần chạy voice-to-text trước khi tóm tắt")

    # Độ tin cậy thấp là CẢNH BÁO, không phải cổng chặn: người dùng tự quyết định soát lại
    # trước hay tóm tắt ngay. Chỉ chặn vì lý do kỹ thuật thật (chưa có transcript, đang chạy).
    # `for_contract` / `stt_confidence_bypassed` vẫn được lưu cho UI + audit, không còn gác cửa.

    return _dat_vao_hang_doi(
        db,
        job_id,
        summarize_job,
        OperationType.SUMMARY,
    )


@router.post(
    "/jobs/{job_id}/operations/{run_id}/cancel",
    response_model=OperationStateResponse,
    summary="Huỷ đúng một lượt nhận dạng/tóm tắt của file",
)
def cancel_voice_operation(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
    run_id: uuid.UUID,
) -> OperationStateResponse:
    return user_operation_service.cancel_user_operation(
        db,
        user.id,
        OperationSourceType.AUDIO_JOB,
        job_id,
        run_id,
    )


@router.get(
    "/jobs/{job_id}/summary",
    response_model=JobSummaryResponse,
    summary="Lấy bản tóm tắt, trích dẫn nguồn và mốc highlight",
)
def get_summary(
    db: DbSession,
    user: CurrentUser,
    job_id: uuid.UUID,
) -> JobSummaryResponse:
    return voice_service.get_summary(
        db,
        user.id,
        job_id,
    )
