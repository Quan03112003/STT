import uuid
from types import SimpleNamespace

from src.api.endpoints import voice


def test_speaker_suggestion_endpoint_delegates_with_current_user(monkeypatch):
    job_id = uuid.uuid4()
    user_id = uuid.uuid4()
    expected = SimpleNamespace(job_id=job_id)
    captured = {}

    def fake_refresh(db, requested_user_id, requested_job_id):
        captured.update(db=db, user_id=requested_user_id, job_id=requested_job_id)
        return expected

    monkeypatch.setattr(voice.voice_service, "refresh_speaker_suggestions", fake_refresh)
    db = SimpleNamespace()

    result = voice.refresh_speaker_suggestions(
        db=db,
        user=SimpleNamespace(id=user_id),
        job_id=job_id,
    )

    assert result is expected
    assert captured == {"db": db, "user_id": user_id, "job_id": job_id}


def test_speaker_suggestion_route_is_registered():
    match = [
        route
        for route in voice.router.routes
        if route.path == "/voice/jobs/{job_id}/speaker-suggestions"
    ]
    assert len(match) == 1
    assert "POST" in match[0].methods
