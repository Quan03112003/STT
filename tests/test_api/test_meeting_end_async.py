from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.api.endpoints import meeting as endpoint
from src.services.meeting_finalization_service import finalize_meeting_job


@pytest.mark.asyncio
async def test_end_enqueues_finalizer_and_returns_without_running_it(monkeypatch):
    meeting_id = uuid.uuid4()
    user = SimpleNamespace(id=uuid.uuid4())
    meeting = SimpleNamespace(
        id=meeting_id,
        host_id=user.id,
        rq_job_id=None,
        progress_stage=None,
        progress_pct=None,
    )
    response = SimpleNamespace(id=meeting_id, status="ended")
    committed = []
    db = SimpleNamespace(commit=lambda: committed.append(True))
    enqueued = {}

    class FakeQueue:
        def enqueue(self, function, *args, **kwargs):
            enqueued.update(function=function, args=args, kwargs=kwargs)
            return SimpleNamespace(id="meeting-finalize-test")

    monkeypatch.setattr(endpoint.meeting_service, "end_meeting", lambda *args, **kwargs: response)
    monkeypatch.setattr(endpoint.meeting_service, "_load_meeting", lambda *args, **kwargs: meeting)
    monkeypatch.setattr(endpoint.meeting_service, "get_meeting", lambda *args, **kwargs: response)
    monkeypatch.setattr(endpoint, "get_queue", lambda: FakeQueue())
    monkeypatch.setattr(endpoint, "get_settings", lambda: SimpleNamespace(rq_max_retry=2))
    monkeypatch.setattr(endpoint.signal_manager, "broadcast", AsyncMock())

    result = await endpoint.end_meeting(
        meeting_id=meeting_id,
        db=db,
        user=user,
        recording=None,
        final_segment_count=4,
    )

    assert result is response
    assert enqueued["function"] is finalize_meeting_job
    assert enqueued["args"] == (meeting_id, 4)
    assert meeting.rq_job_id == "meeting-finalize-test"
    assert meeting.progress_stage == "queued"
    assert committed
