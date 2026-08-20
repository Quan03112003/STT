import uuid
from types import SimpleNamespace

import pytest

from src.api.endpoints import voice
from src.core.exceptions import ConflictError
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


def test_start_summarize_contract_khong_do_duoc_confidence_tra_409(monkeypatch) -> None:
    job_id = uuid.uuid4()
    job = SimpleNamespace(
        status=AudioJobStatus.DONE,
        has_transcript=True,
        for_contract=True,
        stt_confidence_bypassed=False,
    )
    monkeypatch.setattr(voice.voice_service, "get_job", lambda *_args: job)
    monkeypatch.setattr(
        voice.voice_service,
        "thong_ke_do_tin_cay",
        lambda *_args: (2, 0, 0),
    )

    with pytest.raises(ConflictError) as exc_info:
        voice.start_summarize(
            db=SimpleNamespace(),
            user=SimpleNamespace(id=uuid.uuid4()),
            job_id=job_id,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "stt_confidence_unavailable"
    assert "worker STT đang chạy bản cũ" not in exc_info.value.message
    assert "Không có dữ liệu độ tin cậy STT" in exc_info.value.message


def test_start_summarize_contract_khong_do_duoc_confidence_da_bypass_thi_xep_hang(
    monkeypatch,
) -> None:
    job_id = uuid.uuid4()
    job = SimpleNamespace(
        status=AudioJobStatus.DONE,
        has_transcript=True,
        for_contract=True,
        stt_confidence_bypassed=True,
    )
    response = SimpleNamespace(status=AudioJobStatus.PENDING)
    monkeypatch.setattr(voice.voice_service, "get_job", lambda *_args: job)
    monkeypatch.setattr(
        voice.voice_service,
        "thong_ke_do_tin_cay",
        lambda *_args: (2, 0, 0),
    )
    monkeypatch.setattr(voice, "_dat_vao_hang_doi", lambda *_args: response)

    result = voice.start_summarize(
        db=SimpleNamespace(),
        user=SimpleNamespace(id=uuid.uuid4()),
        job_id=job_id,
    )

    assert result is response


def test_start_summarize_doan_confidence_thap_van_bi_chan_du_da_bypass(
    monkeypatch,
) -> None:
    job_id = uuid.uuid4()
    job = SimpleNamespace(
        status=AudioJobStatus.DONE,
        has_transcript=True,
        for_contract=True,
        stt_confidence_bypassed=True,
    )
    monkeypatch.setattr(voice.voice_service, "get_job", lambda *_args: job)
    monkeypatch.setattr(
        voice.voice_service,
        "thong_ke_do_tin_cay",
        lambda *_args: (2, 2, 1),
    )

    with pytest.raises(ConflictError) as exc_info:
        voice.start_summarize(
            db=SimpleNamespace(),
            user=SimpleNamespace(id=uuid.uuid4()),
            job_id=job_id,
        )

    assert exc_info.value.code == "transcript_review_required"


def test_start_summarize_khong_phai_contract_van_thanh_cong(monkeypatch) -> None:
    job_id = uuid.uuid4()
    job = SimpleNamespace(
        status=AudioJobStatus.DONE,
        has_transcript=True,
        for_contract=False,
    )
    response = SimpleNamespace(status=AudioJobStatus.PENDING)
    monkeypatch.setattr(voice.voice_service, "get_job", lambda *_args: job)
    monkeypatch.setattr(
        voice.voice_service,
        "thong_ke_do_tin_cay",
        lambda *_args: pytest.fail("Job thường không được đi qua cổng confidence"),
    )
    monkeypatch.setattr(voice, "_dat_vao_hang_doi", lambda *_args: response)

    result = voice.start_summarize(
        db=SimpleNamespace(),
        user=SimpleNamespace(id=uuid.uuid4()),
        job_id=job_id,
    )

    assert result is response
