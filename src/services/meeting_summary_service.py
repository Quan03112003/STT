"""Nối transcript họp LiveKit → multi-agent tóm tắt có sẵn (`run_meeting_pipeline`).

Không sửa curator/analyst/critic/highlighter. Đọc `transcript_segments` theo meeting_id,
sort start_ms, chạy pipeline một lần, ghi JSON cạnh file ghi âm.

POST chỉ xếp hàng + chạy nền; GET poll `progress_stage` / `progress_pct` giống job file MP3.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path

from redis.exceptions import RedisError
from rq import Retry
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.agents.formatting import parse_transcript, to_meeting_format
from src.agents.meeting_graph import run_meeting_pipeline
from src.agents.nodes.fact_extractor import extract_facts
from src.config import get_settings
from src.core.exceptions import BadRequestError, ExternalServiceError
from src.core.logging import get_logger
from src.db.enums import ClaimType, FactSourceType
from src.db.models import Citation, Fact, Meeting, SummaryItem, User
from src.db.session import SessionLocal
from src.models.meeting_summary import LiveMeetingSummaryResponse
from src.models.operation import OperationSourceType, OperationStatus, OperationType
from src.queue import get_queue, get_redis
from src.services import meeting_service, meeting_transcript_service, operation_service
from src.services.agent_telemetry_service import agent_user_context
from src.services.audio_pipeline_service import PipelinePersistenceTarget, _ghi_ket_qua

logger = get_logger(__name__)

SUMMARY_ROOT = Path("data/meeting_recordings")

# on_step báo khi node VỪA XONG — nhãn là bước kế tiếp (cùng cách audio_pipeline_service).
_SAU_NODE = {
    "curator": (68, "Tóm tắt nội dung (Analyst)"),
    "analyst": (78, "Kiểm chứng bằng chứng (Critic)"),
    "critic": (88, "Chọn đoạn nổi bật (Highlighter)"),
    "highlighter": (93, "Trích sự kiện"),
    "fact_extractor": (93, "Trích sự kiện"),
}


def _canonical_transcript_in_progress(meeting: Meeting) -> bool:
    progress_stage = getattr(meeting, "progress_stage", None) or ""
    return progress_stage in {
        "queued",
        "finalizing_recording",
        "draining_stream",
        "transcribing",
        "retranscribing",
    } or progress_stage.startswith((
        "Đang kết nối PhoWhisper",
        "PhoWhisper Modal đang",
    ))

def enqueue_meeting_summary_after_end(
    user_id: uuid.UUID,
    meeting_id: uuid.UUID,
    *,
    title: str,
    segment_count: int,
    start_ms: int,
    end_ms: int,
) -> str | None:
    """Xếp đúng một job Curator -> Analyst sau END, không chặn bước lưu recording."""
    redis = get_redis()
    guard_key = f"meeting-summary:auto:{meeting_id}"
    if not redis.set(guard_key, "queued", nx=True, ex=7 * 24 * 60 * 60):
        return None

    try:
        _write_progress(
            meeting_id,
            title,
            status="processing",
            segment_count=segment_count,
            start_ms=start_ms,
            end_ms=end_ms,
            progress_stage="Đang chờ Curator sửa transcript",
            progress_pct=50,
        )
        job = get_queue().enqueue(
            _run_summary_job,
            user_id,
            meeting_id,
            True,
            job_id=f"meeting-summary-auto-{meeting_id}",
            retry=Retry(max=2, interval=[30, 120]),
        )
    except Exception:
        redis.delete(guard_key)
        raise
    return job.id


def _summary_path(meeting_id: uuid.UUID) -> Path:
    return SUMMARY_ROOT / str(meeting_id) / "summary.json"


def _to_response(
    meeting_id: uuid.UUID,
    title: str,
    *,
    status: str,
    is_host: bool = False,
    segment_count: int = 0,
    start_ms: int = 0,
    end_ms: int = 0,
    payload: dict | None = None,
    active_operation=None,
) -> LiveMeetingSummaryResponse:
    data = payload or {}
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    overview = summary.get("overview") or data.get("overview")
    items = summary.get("items") or data.get("items") or []
    done = status == "done"
    return LiveMeetingSummaryResponse(
        meeting_id=meeting_id,
        title=title,
        status=status,
        is_host=is_host,
        segment_count=segment_count,
        start_ms=start_ms,
        end_ms=end_ms,
        overview=overview,
        items=list(items),
        highlights=list(data.get("highlights") or []),
        facts=list(data.get("facts") or []),
        fact_warnings=list(data.get("fact_warnings") or []),
        pipeline_error=data.get("pipeline_error"),
        agent_timings_ms=dict(data.get("agent_timings_ms") or {}),
        progress_stage=data.get("progress_stage"),
        progress_pct=int(data.get("progress_pct") if data.get("progress_pct") is not None else (100 if done else 0)),
        active_operation=active_operation,
    )


def _save(out: LiveMeetingSummaryResponse) -> None:
    path = _summary_path(out.meeting_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(f".json.{uuid.uuid4().hex}.tmp")
    temporary_path.write_text(out.model_dump_json(indent=2), encoding="utf-8")
    temporary_path.replace(path)


def _write_progress(
    meeting_id: uuid.UUID,
    title: str,
    *,
    status: str,
    segment_count: int,
    start_ms: int,
    end_ms: int,
    progress_stage: str,
    progress_pct: int,
    payload: dict | None = None,
    run_id: uuid.UUID | None = None,
) -> LiveMeetingSummaryResponse:
    data = dict(payload or {})
    data["progress_stage"] = progress_stage
    data["progress_pct"] = max(0, min(100, progress_pct))
    out = _to_response(
        meeting_id,
        title,
        status=status,
        segment_count=segment_count,
        start_ms=start_ms,
        end_ms=end_ms,
        payload=data,
    )
    if run_id is not None:
        operation_service.check_active(run_id)
        operation_service.set_progress(run_id, progress_stage)
    else:
        _save(out)
    return out


def get_meeting_summary(db: Session, user: User, meeting_id: uuid.UUID) -> LiveMeetingSummaryResponse:
    meeting = meeting_service._load_meeting(db, meeting_id)
    meeting_transcript_service._require_meeting_member(meeting, user)
    rows = meeting_transcript_service._load_segments(db, meeting_id)
    active_operation = operation_service.get_current_operation(
        OperationSourceType.MEETING,
        meeting_id,
        OperationType.SUMMARY,
    )
    start_ms = rows[0].start_ms if rows else 0
    end_ms = rows[-1].end_ms if rows else 0
    if _canonical_transcript_in_progress(meeting):
        return _to_response(
            meeting.id,
            meeting.title,
            status="processing",
            is_host=meeting.host_id == user.id,
            segment_count=0,
            start_ms=0,
            end_ms=0,
            payload={
                "progress_stage": "Transcript chuẩn đang được tạo từ bản ghi",
                "progress_pct": int(getattr(meeting, "progress_pct", 0) or 0),
            },
        )
    path = _summary_path(meeting_id)
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if active_operation and active_operation.status in {
            OperationStatus.QUEUED,
            OperationStatus.RUNNING,
            OperationStatus.CANCEL_REQUESTED,
        }:
            raw = {
                **raw,
                "progress_stage": active_operation.progress_stage,
                "progress_pct": int(raw.get("progress_pct") or 50),
            }
        return _to_response(
            meeting.id,
            meeting.title,
            status=(
                "processing"
                if active_operation and active_operation.status in {
                    OperationStatus.QUEUED,
                    OperationStatus.RUNNING,
                    OperationStatus.CANCEL_REQUESTED,
                }
                else raw.get("status") or "done"
            ),
            is_host=meeting.host_id == user.id,
            segment_count=raw.get("segment_count") or len(rows),
            start_ms=raw.get("start_ms") or start_ms,
            end_ms=raw.get("end_ms") or end_ms,
            payload=raw,
            active_operation=active_operation,
        )
    return _to_response(
        meeting.id,
        meeting.title,
        is_host=meeting.host_id == user.id,
        segment_count=len(rows),
        start_ms=start_ms,
        end_ms=end_ms,
        payload=(
            {
                "progress_stage": active_operation.progress_stage,
                "progress_pct": 50,
            }
            if active_operation and active_operation.status in {
                OperationStatus.QUEUED,
                OperationStatus.RUNNING,
                OperationStatus.CANCEL_REQUESTED,
            }
            else None
        ),
        active_operation=active_operation,
        status=(
            "processing"
            if active_operation and active_operation.status in {
                OperationStatus.QUEUED,
                OperationStatus.RUNNING,
                OperationStatus.CANCEL_REQUESTED,
            }
            else "ready" if rows else "empty"
        ),
    )


def start_meeting_summary(db: Session, user: User, meeting_id: uuid.UUID) -> LiveMeetingSummaryResponse:
    """Xếp hàng tóm tắt (trả ngay) — worker ghép start_ms rồi gọi multi-agent sẵn có."""
    current = get_meeting_summary(db, user, meeting_id)
    if current.status == "processing":
        return current
    if current.segment_count <= 0:
        raise BadRequestError(
            "Chưa có transcript. Kết thúc họp, đợi STT từng người xong, rồi bấm tóm tắt."
        )

    operation = operation_service.create_operation(
        operation_type=OperationType.SUMMARY,
        source_type=OperationSourceType.MEETING,
        source_id=meeting_id,
        user_id=user.id,
        progress_stage="Đang chờ trong hàng đợi tóm tắt",
    )
    try:
        rq_job = get_queue().enqueue(
            _run_summary_job,
            user.id,
            meeting_id,
            False,
            operation.run_id,
            job_id=f"meeting-summary-{meeting_id}-{uuid.uuid4().hex[:8]}",
            retry=Retry(max=get_settings().rq_max_retry, interval=[30, 120]),
        )
    except RedisError as exc:
        operation_service.mark_failed(operation.run_id)
        raise ExternalServiceError("Hàng đợi tóm tắt chưa sẵn sàng. Vui lòng thử lại.") from exc

    operation_service.attach_rq_job(operation.run_id, rq_job.id)
    _write_progress(
        meeting_id,
        current.title,
        status="processing",
        segment_count=current.segment_count,
        start_ms=current.start_ms,
        end_ms=current.end_ms,
        progress_stage="Đang chờ trong hàng đợi tóm tắt",
        progress_pct=50,
        run_id=operation.run_id,
    )
    meeting = db.get(Meeting, meeting_id)
    if meeting is not None:
        meeting.rq_job_id = rq_job.id
        meeting.progress_stage = "summarizing"
        meeting.progress_pct = 0
        db.commit()
    return get_meeting_summary(db, user, meeting_id)


def _run_summary_job(
    user_id: uuid.UUID,
    meeting_id: uuid.UUID,
    raise_on_error: bool = False,
    run_id: uuid.UUID | None = None,
) -> None:
    db = SessionLocal()
    try:
        if run_id is not None:
            operation_service.mark_running(run_id)
        user = db.get(User, user_id)
        if user is None:
            raise BadRequestError("Không tìm thấy người dùng để tóm tắt")
        # Không chặn theo trạng thái soát transcript: cảnh báo độ tin cậy thấp chỉ là gợi ý
        # chất lượng, người dùng có quyền tóm tắt ngay trên transcript chưa soát.
        with operation_service.operation_context(run_id):
            summarize_meeting(db, user, meeting_id, run_id=run_id)
        meeting = db.get(Meeting, meeting_id)
        if meeting is not None:
            meeting.progress_stage = "ready"
            meeting.progress_pct = 100
            db.commit()
    except operation_service.OperationCanceled:
        db.rollback()
        logger.info(
            "STALE_RESULT_DISCARDED operation_run_id=%s operation_type=summary source_id=%s",
            run_id,
            meeting_id,
        )
    except Exception as exc:
        logger.exception("Meeting summary job failed meeting=%s", meeting_id)
        if run_id is not None:
            db.rollback()
            operation_service.mark_failed(run_id)
            meeting = db.get(Meeting, meeting_id)
            if meeting is not None:
                meeting.progress_stage = "transcript_ready"
                meeting.progress_pct = 100
                db.commit()
            if raise_on_error:
                raise
            return
        path = _summary_path(meeting_id)
        raw: dict = {}
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
        _write_progress(
            meeting_id,
            str(raw.get("title") or "Cuộc họp"),
            status="error",
            segment_count=int(raw.get("segment_count") or 0),
            start_ms=int(raw.get("start_ms") or 0),
            end_ms=int(raw.get("end_ms") or 0),
            progress_stage="Tóm tắt lỗi",
            progress_pct=int(raw.get("progress_pct") or 0),
            payload={**raw, "pipeline_error": str(exc)},
        )
        meeting = db.get(Meeting, meeting_id)
        if meeting is not None:
            meeting.progress_stage = "failed_summary"
            meeting.progress_pct = None
            db.commit()
        if raise_on_error:
            raise
    finally:
        db.close()


def _xoa_ket_qua_meeting(db: Session, meeting_id: uuid.UUID) -> None:
    """Xoá claims cũ của meeting; citation đa hình phải bị xoá trước claim."""
    fact_ids = select(Fact.id).where(
        Fact.source_type == FactSourceType.MEETING.value,
        Fact.source_id == meeting_id,
    )
    db.execute(
        delete(Citation).where(
            Citation.claim_type == ClaimType.FACT,
            Citation.claim_id.in_(fact_ids),
        )
    )
    db.execute(
        delete(Fact).where(
            Fact.source_type == FactSourceType.MEETING.value,
            Fact.source_id == meeting_id,
        )
    )

    summary_item_ids = select(SummaryItem.id).where(
        SummaryItem.meeting_id == meeting_id
    )
    db.execute(
        delete(Citation).where(
            Citation.claim_type == ClaimType.SUMMARY_ITEM,
            Citation.claim_id.in_(summary_item_ids),
        )
    )
    db.execute(delete(SummaryItem).where(SummaryItem.meeting_id == meeting_id))
    db.flush()


def summarize_meeting(
    db: Session,
    user: User,
    meeting_id: uuid.UUID,
    *,
    run_id: uuid.UUID | None = None,
) -> LiveMeetingSummaryResponse:
    """Gộp mọi speaker theo start_ms → chạy multi-agent → lưu summary.json."""
    meeting = meeting_service._load_meeting(db, meeting_id)
    meeting_transcript_service._require_meeting_member(meeting, user)
    rows = meeting_transcript_service._load_segments(db, meeting_id)
    if not rows:
        raise BadRequestError(
            "Chưa có transcript. Kết thúc họp, đợi STT từng người xong, rồi bấm tóm tắt."
        )

    _write_progress(
        meeting.id,
        meeting.title,
        status="processing",
        segment_count=len(rows),
        start_ms=rows[0].start_ms,
        end_ms=rows[-1].end_ms,
        progress_stage="Đang ghép transcript theo start_ms / end_ms",
        progress_pct=42,
        run_id=run_id,
    )

    source_rows = [
        row for row in rows if (row.text_cleaned or row.text_raw or "").strip()
    ]
    # `text_raw`/`text_cleaned` truyền TÁCH BẠCH (không gộp vào một khoá "text" như trước) —
    # để `parse_transcript()` dựng đúng `Segment.text_cleaned` khi Curator NỀN đã chạy ở End
    # Meeting, thay vì luôn coi transcript là "chưa qua Curator".
    da_curate_du = bool(source_rows) and all(
        (row.text_cleaned or "").strip() for row in source_rows
    )
    items = [
        {
            "text_raw": (row.text_raw or "").strip(),
            "text_cleaned": (row.text_cleaned or "").strip(),
            "start": row.start_ms / 1000,
            "duration": max(0, row.end_ms - row.start_ms) / 1000,
            "speaker_label": row.speaker_label,
            "speaker_user_id": str(row.speaker_user_id) if row.speaker_user_id else None,
        }
        for row in source_rows
    ]
    if not items:
        raise BadRequestError("Transcript không có câu nói nào để tóm tắt")

    duration = meeting_service._duration_sec(meeting)
    if duration <= 0:
        duration = max(1, (rows[-1].end_ms + 999) // 1000)

    meeting_json = to_meeting_format(
        items,
        title=meeting.title,
        meeting_id=str(meeting.id),
        total_duration_sec=duration,
    )
    transcript = parse_transcript(meeting_json, default_title=meeting.title)

    _write_progress(
        meeting.id,
        meeting.title,
        status="processing",
        segment_count=len(items),
        start_ms=rows[0].start_ms,
        end_ms=rows[-1].end_ms,
        progress_stage=(
            "Transcript đã sạch sẵn (bỏ qua Curator)" if da_curate_du else "Làm sạch transcript (Curator)"
        ),
        progress_pct=58,
        run_id=run_id,
    )

    agent_started = time.perf_counter()
    agent_done_at: dict[str, float] = {}
    agent_timings_ms: dict[str, int] = {}

    def _on_step(ten_node: str, _anh: dict) -> None:
        if run_id is not None:
            operation_service.check_active(run_id)
        now = time.perf_counter()
        dependency = {
            "curator": None,
            "analyst": "curator",
            "fact_extractor": "curator",
            "critic": "analyst",
            "highlighter": "critic",
        }.get(ten_node)
        base = agent_started if dependency is None else agent_done_at.get(dependency, agent_started)
        agent_timings_ms[ten_node] = round((now - base) * 1000)
        agent_done_at[ten_node] = now
        pct, stage = _SAU_NODE.get(ten_node, (70, ten_node))
        _write_progress(
            meeting.id,
            meeting.title,
            status="processing",
            segment_count=len(items),
            start_ms=rows[0].start_ms,
            end_ms=rows[-1].end_ms,
            progress_stage=stage,
            progress_pct=pct,
            run_id=run_id,
        )

    async def _chay() -> dict:
        with agent_user_context(user.id):
            payload = await run_meeting_pipeline(
                transcript, on_step=_on_step, skip_curator=da_curate_du
            )
        payload["agent_timings_ms"] = {
            **agent_timings_ms,
            "multi_agent_total": round((time.perf_counter() - agent_started) * 1000),
        }
        if not payload.get("facts"):
            if run_id is not None:
                operation_service.check_active(run_id)
            _write_progress(
                meeting.id,
                meeting.title,
                status="processing",
                segment_count=len(items),
                start_ms=rows[0].start_ms,
                end_ms=rows[-1].end_ms,
                progress_stage="Trích sự kiện",
                progress_pct=93,
                run_id=run_id,
            )
            facts, warnings = await extract_facts(transcript.segments, transcript.blocks)
            payload["facts"] = [fact.model_dump(mode="json") for fact in facts]
            payload["fact_warnings"] = list(payload.get("fact_warnings") or []) + list(warnings)
        return payload

    logger.info(
        "Summarize meeting=%s segments=%s range=%s-%sms",
        meeting_id,
        len(items),
        rows[0].start_ms,
        rows[-1].end_ms,
    )
    payload = asyncio.run(_chay())
    if run_id is not None:
        operation_service.check_active(run_id)
        if payload.get("pipeline_error"):
            raise RuntimeError(str(payload["pipeline_error"]))
    id_theo_ma = {f"S{i}": row.id for i, row in enumerate(source_rows)}
    row_theo_ma = {f"S{i}": row for i, row in enumerate(source_rows)}
    # Curator sửa Segment tại chỗ. Ghi bản sửa về DB để UI và các lần đọc sau
    # dùng đúng transcript đã được làm sạch, thay vì chỉ dùng tạm trong Analyst.
    status = "error" if payload.get("pipeline_error") else "done"
    payload["progress_stage"] = "Hoàn tất" if status == "done" else "Tóm tắt lỗi"
    payload["progress_pct"] = 100 if status == "done" else 95
    out = _to_response(
        meeting.id,
        meeting.title,
        status=status,
        is_host=meeting.host_id == user.id,
        segment_count=len(items),
        start_ms=rows[0].start_ms,
        end_ms=rows[-1].end_ms,
        payload=payload,
        active_operation=(operation_service.get_operation(run_id) if run_id else None),
    )

    def _persist() -> None:
        for segment in transcript.segments:
            row = row_theo_ma.get(segment.id)
            if row is not None:
                row.text_cleaned = (segment.text_cleaned or segment.text_raw or "").strip()
        _xoa_ket_qua_meeting(db, meeting.id)
        summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
        overview = summary.get("overview") or payload.get("overview")
        meeting.overview = overview if isinstance(overview, str) and overview.strip() else None
        _ghi_ket_qua(
            db,
            PipelinePersistenceTarget.meeting(meeting.id),
            transcript,
            id_theo_ma,
            payload,
        )
        meeting.progress_stage = "ready"
        meeting.progress_pct = 100
        meeting.rq_job_id = None
        db.commit()
        _save(out.model_copy(update={"active_operation": None}))

    if run_id is not None:
        with operation_service.completion_guard(run_id):
            _persist()
            operation_service.mark_succeeded(run_id)
    else:
        _persist()
    return out
