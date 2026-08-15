import uuid
from types import SimpleNamespace

from src.api.endpoints import voice
from src.db.enums import AudioJobStatus
from src.db.models import AudioJob


class FakeDb:
    def __init__(self, orm) -> None:
        self.orm = orm
        self.committed = False

    def get(self, model, job_id):
        assert model is AudioJob
        assert job_id == self.orm.id
        return self.orm

    def commit(self) -> None:
        self.committed = True


def test_start_transcribe_resolves_title_and_explicit_hotwords(monkeypatch) -> None:
    job_id = uuid.uuid4()
    user_id = uuid.uuid4()
    orm = SimpleNamespace(
        id=job_id,
        title="Họp VEC tại Bến Lức.mp3",
        num_speakers=None,
        stt_hotwords=None,
    )
    db = FakeDb(orm)
    response = SimpleNamespace(status=AudioJobStatus.PENDING)
    captured: dict[str, str | None] = {}

    monkeypatch.setattr(voice.voice_service, "get_job", lambda *_args: response)

    def fake_resolve(*, title: str, explicit: str | None) -> str:
        captured["title"] = title
        captured["explicit"] = explicit
        return "Bến Lức, VEC, J3-1"

    monkeypatch.setattr(voice, "resolve_meeting_hotwords", fake_resolve)
    monkeypatch.setattr(
        voice,
        "_dat_vao_hang_doi",
        lambda *_args: response,
    )

    result = voice.start_transcribe(
        db=db,
        user=SimpleNamespace(id=user_id),
        job_id=job_id,
        num_speakers=3,
        hotwords="ben luc, VEC, J3-1",
    )

    assert result is response
    assert captured == {
        "title": "Họp VEC tại Bến Lức.mp3",
        "explicit": "ben luc, VEC, J3-1",
    }
    assert orm.num_speakers == 3
    assert orm.stt_hotwords == "Bến Lức, VEC, J3-1"
    assert db.committed is True
