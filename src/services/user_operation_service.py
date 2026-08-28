"""Authenticated cancellation orchestration for one exact user operation."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.exceptions import ForbiddenError, NotFoundError
from src.db.enums import AudioJobStatus
from src.db.models import AudioJob, Meeting, MeetingParticipant, TranscriptSegment
from src.models.operation import OperationSourceType, OperationStateResponse, OperationStatus
from src.services import operation_service
from src.services.operation_cancellation import cancel_modal_call, cancel_rq_job

logger = logging.getLogger(__name__)


def _authorize(
    db: Session,
    user_id: uuid.UUID,
    source_type: OperationSourceType,
    source_id: uuid.UUID,
) -> AudioJob | Meeting:
    if source_type == OperationSourceType.AUDIO_JOB:
        source = db.get(AudioJob, source_id)
        if source is None:
            raise NotFoundError("Không tìm thấy file")
        if source.user_id != user_id:
            raise ForbiddenError("Bạn không có quyền huỷ tiến trình này")
        return source

    source = db.get(Meeting, source_id)
    if source is None:
        raise NotFoundError("Không tìm thấy cuộc họp")
    member = source.host_id == user_id or db.scalar(
        select(MeetingParticipant.meeting_id).where(
            MeetingParticipant.meeting_id == source_id,
            MeetingParticipant.user_id == user_id,
        )
    ) is not None
    if not member:
        raise ForbiddenError("Bạn không có quyền huỷ tiến trình này")
    return source


def cancel_user_operation(
    db: Session,
    user_id: uuid.UUID,
    source_type: OperationSourceType,
    source_id: uuid.UUID,
    run_id: uuid.UUID,
) -> OperationStateResponse:
    state = operation_service.get_operation(run_id)
    if state is None or state.source_type != source_type or state.source_id != source_id:
        raise NotFoundError("Không tìm thấy lượt xử lý")
    if operation_service.operation_user_id(run_id) != user_id:
        raise ForbiddenError("Bạn không có quyền huỷ tiến trình này")
    source = _authorize(db, user_id, source_type, source_id)

    requested = operation_service.request_cancel(run_id)
    if requested.status == OperationStatus.SUCCEEDED:
        return requested

    try:
        cancel_modal_call(str(run_id), requested.modal_call_id)
    except Exception:
        logger.exception(
            "Modal cleanup failed after logical cancel operation_run_id=%s modal_call_id=%s",
            run_id,
            requested.modal_call_id,
        )
    try:
        cancel_rq_job(str(run_id), requested.rq_job_id)
    except Exception:
        logger.exception(
            "RQ cleanup failed after logical cancel operation_run_id=%s rq_job_id=%s",
            run_id,
            requested.rq_job_id,
        )

    if isinstance(source, AudioJob):
        has_transcript = db.scalar(
            select(TranscriptSegment.id)
            .where(TranscriptSegment.job_id == source.id)
            .limit(1)
        ) is not None
        source.status = AudioJobStatus.DONE if has_transcript else AudioJobStatus.PENDING
        source.progress_stage = None
        source.progress_stt = None
        source.progress_diarize = None
        source.rq_job_id = None
        source.error_message = None
        source.completed_at = datetime.now(UTC)
    else:
        has_transcript = db.scalar(
            select(TranscriptSegment.id)
            .where(TranscriptSegment.meeting_id == source.id)
            .limit(1)
        ) is not None
        source.progress_stage = "transcript_ready" if has_transcript else "canceled"
        source.progress_pct = 100 if has_transcript else None
        source.rq_job_id = None
    db.commit()
    return operation_service.mark_canceled(run_id)

