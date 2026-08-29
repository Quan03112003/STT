"""Regression tests cho cancellation đúng RQ/Modal run và không phá dữ liệu ổn định."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from rq.job import JobStatus

from src.core.exceptions import ForbiddenError
from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, TranscriptSegment, User
from src.models.operation import (
    OperationSourceType,
    OperationStateResponse,
    OperationStatus,
    OperationType,
)
from src.services import (
    meeting_transcript_service,
    operation_cancellation,
    operation_service,
    stt_modal,
    user_operation_service,
)


def _state(
    *,
    source_id: uuid.UUID,
    status: OperationStatus,
    rq_job_id: str | None = "rq-exact",
    modal_call_id: str | None = "fc-exact",
) -> OperationStateResponse:
    return OperationStateResponse(
        run_id=uuid.uuid4(),
        operation_type=OperationType.RETRANSCRIBE,
        source_type=OperationSourceType.AUDIO_JOB,
        source_id=source_id,
        status=status,
        rq_job_id=rq_job_id,
        modal_call_id=modal_call_id,
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [(JobStatus.QUEUED, "canceled"), (JobStatus.STARTED, "stop_requested")],
)
def test_cancel_rq_targets_only_exact_job(monkeypatch, status, expected):
    events: list[tuple[str, str]] = []

    class FakeJob:
        def get_status(self, refresh=True):
            return status

        def cancel(self):
            events.append(("cancel", "rq-exact"))

    monkeypatch.setattr(operation_cancellation, "get_redis", lambda: object())
    monkeypatch.setattr(
        operation_cancellation.Job,
        "fetch",
        lambda job_id, connection: FakeJob() if job_id == "rq-exact" else None,
    )
    monkeypatch.setattr(
        operation_cancellation,
        "send_stop_job_command",
        lambda connection, job_id: events.append(("stop", job_id)),
    )

    assert operation_cancellation.cancel_rq_job("run-exact", "rq-exact") == expected
    assert events == [(("stop" if status == JobStatus.STARTED else "cancel"), "rq-exact")]


def test_modal_call_handle_is_attached_waited_and_cleared(monkeypatch):
    events: list[str] = []

    class FakeCall:
        object_id = "fc-tracked"

        def get(self, timeout=None):
            events.append(f"get:{timeout}")
            return {"ok": True}

    monkeypatch.setattr(operation_service, "current_run_id", lambda: "run-tracked")
    monkeypatch.setattr(
        operation_service,
        "attach_modal_call",
        lambda run_id, call_id: events.append(f"attach:{run_id}:{call_id}") or True,
    )
    monkeypatch.setattr(operation_service, "check_active", lambda run_id: None)
    monkeypatch.setattr(
        operation_service,
        "clear_modal_call",
        lambda run_id, call_id: events.append(f"clear:{run_id}:{call_id}"),
    )

    assert stt_modal._wait_cancellable_call(FakeCall()) == {"ok": True}
    assert events == [
        "attach:run-tracked:fc-tracked",
        "get:1.0",
        "clear:run-tracked:fc-tracked",
    ]


def test_modal_cancel_uses_exact_function_call_id(monkeypatch):
    events: list[str] = []
    fake_call = SimpleNamespace(cancel=lambda: events.append("cancel"))
    import modal

    monkeypatch.setattr(
        modal.FunctionCall,
        "from_id",
        lambda call_id: events.append(f"from:{call_id}") or fake_call,
    )

    assert operation_cancellation.cancel_modal_call("run-exact", "fc-exact") == "cancel_requested"
    assert events == ["from:fc-exact", "cancel"]


def test_audio_cancel_preserves_previous_transcript_and_orders_external_cleanup(
    db_session, monkeypatch
):
    user = User(email="cancel@example.com", full_name="Cancel", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.flush()
    job = AudioJob(
        user_id=user.id,
        title="Stable V1",
        status=AudioJobStatus.PROCESSING,
        source_object_key="audio/stable.mp3",
    )
    db_session.add(job)
    db_session.flush()
    old = TranscriptSegment(job_id=job.id, start_ms=0, end_ms=1000, text_raw="kết quả cũ")
    db_session.add(old)
    db_session.commit()

    requested = _state(source_id=job.id, status=OperationStatus.CANCEL_REQUESTED)
    run_id = requested.run_id
    canceled = requested.model_copy(update={"status": OperationStatus.CANCELED})
    events: list[str] = []
    monkeypatch.setattr(operation_service, "get_operation", lambda value: requested)
    monkeypatch.setattr(operation_service, "operation_user_id", lambda value: user.id)
    monkeypatch.setattr(operation_service, "request_cancel", lambda value: requested)
    monkeypatch.setattr(operation_service, "mark_canceled", lambda value: canceled)
    monkeypatch.setattr(
        user_operation_service,
        "cancel_modal_call",
        lambda value, call_id: events.append(f"modal:{call_id}"),
    )
    monkeypatch.setattr(
        user_operation_service,
        "cancel_rq_job",
        lambda value, rq_id: events.append(f"rq:{rq_id}"),
    )

    result = user_operation_service.cancel_user_operation(
        db_session,
        user.id,
        OperationSourceType.AUDIO_JOB,
        job.id,
        run_id,
    )

    assert result.status == OperationStatus.CANCELED
    assert events == ["modal:fc-exact", "rq:rq-exact"]
    assert db_session.get(TranscriptSegment, old.id).text_raw == "kết quả cũ"
    assert db_session.get(AudioJob, job.id).status == AudioJobStatus.DONE


def test_cancel_rejects_non_initiating_user(db_session, monkeypatch):
    owner = User(email="owner-cancel@example.com", full_name="Owner", role=UserRole.USER, is_active=True)
    other = User(email="other-cancel@example.com", full_name="Other", role=UserRole.USER, is_active=True)
    db_session.add_all([owner, other])
    db_session.flush()
    job = AudioJob(
        user_id=owner.id,
        title="Private",
        status=AudioJobStatus.PROCESSING,
        source_object_key="audio/private.mp3",
    )
    db_session.add(job)
    db_session.commit()
    state = _state(source_id=job.id, status=OperationStatus.RUNNING)
    monkeypatch.setattr(operation_service, "get_operation", lambda value: state)
    monkeypatch.setattr(operation_service, "operation_user_id", lambda value: owner.id)

    with pytest.raises(ForbiddenError):
        user_operation_service.cancel_user_operation(
            db_session,
            other.id,
            OperationSourceType.AUDIO_JOB,
            job.id,
            state.run_id,
        )


def test_canceled_retranscription_never_swaps_previous_segments(
    db_session, monkeypatch, tmp_path
):
    from src.db.enums import MeetingStatus
    from src.db.models import Meeting

    host = User(email="meeting-cancel@example.com", full_name="Host", role=UserRole.USER, is_active=True)
    db_session.add(host)
    db_session.flush()
    meeting = Meeting(
        host_id=host.id,
        title="Stable meeting",
        room_name=f"C-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db_session.add(meeting)
    db_session.flush()
    old = TranscriptSegment(
        meeting_id=meeting.id,
        start_ms=0,
        end_ms=1000,
        text_raw="transcript V1",
        speaker_user_id=host.id,
    )
    db_session.add(old)
    db_session.commit()
    audio_path = tmp_path / "host.mp3"
    audio_path.write_bytes(b"audio")
    monkeypatch.setattr(
        meeting_transcript_service,
        "_tai_mp3_nguoi_noi",
        lambda meeting_id, user_id: (audio_path, False),
    )
    monkeypatch.setattr(
        meeting_transcript_service,
        "_transcribe_speaker_audio",
        lambda path: [{"start_ms": 0, "end_ms": 1000, "text_raw": "transcript V2"}],
    )
    checks = 0

    def cancel_before_swap(run_id):
        nonlocal checks
        checks += 1
        if checks >= 2:
            raise operation_service.OperationCanceled("cancel race")

    monkeypatch.setattr(operation_service, "check_active", cancel_before_swap)

    with pytest.raises(operation_service.OperationCanceled):
        meeting_transcript_service.retranscribe_meeting(
            db_session, host, meeting.id, uuid.uuid4()
        )

    db_session.expire_all()
    rows = db_session.query(TranscriptSegment).filter_by(meeting_id=meeting.id).all()
    assert [row.text_raw for row in rows] == ["transcript V1"]
