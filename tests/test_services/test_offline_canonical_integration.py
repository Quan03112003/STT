from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from src.db.enums import MeetingStatus
from src.db.models import Meeting, User
from src.services import offline_meeting_stream_service as service
from src.services.meeting_finalization_service import finalize_meeting_job


def test_offline_recording_chunk_uses_canonical_durable_path(
    db_session,
    monkeypatch,
) -> None:
    user = User(email="offline-canonical@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Offline canonical",
        room_name=f"OFF-{uuid.uuid4().hex}",
        mode="offline",
        status=MeetingStatus.LIVE,
        started_at=datetime.now(UTC),
    )
    db_session.add(meeting)
    db_session.commit()
    calls = []
    monkeypatch.setattr(
        service.meeting_stream_service,
        "save_recording_segment",
        lambda meeting_id, sequence, payload: calls.append((meeting_id, sequence, payload)),
    )

    service.ingest_recording_chunk(
        db_session,
        user,
        meeting.id,
        sequence=3,
        payload=b"webm",
    )

    assert calls == [(meeting.id, 3, b"webm")]


def test_offline_end_enqueues_leader_finalizer(
    db_session,
    monkeypatch,
    tmp_path,
) -> None:
    user = User(email="offline-end@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Offline end",
        room_name=f"OFF-{uuid.uuid4().hex}",
        mode="offline",
        status=MeetingStatus.LIVE,
        started_at=datetime.now(UTC),
    )
    db_session.add(meeting)
    db_session.commit()

    segment_dir = tmp_path / str(meeting.id) / "segments"
    segment_dir.mkdir(parents=True)
    (segment_dir / "000000.webm").write_bytes(b"header")
    (segment_dir / "000001.webm").write_bytes(b"tail")
    monkeypatch.setattr(service.meeting_stream_service, "RECORDING_SEGMENTS_DIR", str(tmp_path))

    enqueued = {}

    class FakeQueue:
        connection = object()

        def enqueue(self, function, *args, **kwargs):
            enqueued.update(function=function, args=args, kwargs=kwargs)
            return SimpleNamespace(id="offline-finalize-test")

    monkeypatch.setattr(service, "get_queue", lambda: FakeQueue())
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(rq_max_retry=2))

    result = service.request_end(
        db_session,
        user,
        meeting.id,
        final_sequence=1,
    )

    assert enqueued["function"] is finalize_meeting_job
    assert enqueued["args"] == (meeting.id, 2)
    assert result.status == "ended"
    saved = db_session.get(Meeting, meeting.id)
    assert saved.rq_job_id == "offline-finalize-test"
    assert saved.progress_stage == "queued"
