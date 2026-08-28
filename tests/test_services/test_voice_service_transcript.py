"""Kiểm `voice_service.update_transcript` — đặt tên người nói + nối vân giọng.

Trích embedding thật (sherpa-onnx) và tải audio thật (R2) không chạy trong test — monkeypatch
`_thu_tai_pcm_goc`/`_thu_noi_van_giong` ở đúng ranh giới đó, giữ lại toàn bộ logic thật của
`update_transcript`/`_dat_ten_nguoi_noi` (query, UPDATE, build response).
"""

import pytest

from src.core.exceptions import NotFoundError
from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, Person, TranscriptSegment, User
from src.models.voice import SegmentTextEdit, TranscriptEditRequest
from src.services import voice_service
from src.services.voiceprint_service import GanNhanKetQua, PersonCandidate


def _user(db, email: str = "thuky@example.com") -> User:
    u = User(email=email, full_name="Thư Ký", role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def _job(db, user: User) -> AudioJob:
    job = AudioJob(
        user_id=user.id, title="Họp", status=AudioJobStatus.DONE, source_object_key="audio/x.mp3"
    )
    db.add(job)
    db.flush()
    return job


def _segment(db, job: AudioJob, nhan: str | None, start_ms: int = 0) -> TranscriptSegment:
    seg = TranscriptSegment(
        job_id=job.id, start_ms=start_ms, end_ms=start_ms + 3000,
        text_raw="nội dung gốc", speaker_label=nhan,
    )
    db.add(seg)
    db.flush()
    return seg


def _khong_co_pcm(job: AudioJob) -> None:
    return None


def _pcm_gia() -> object:
    return object()


def _van_giong_that_bai(db, user_id, pcm, segs, ten) -> None:
    return None


def test_bypass_stt_ghi_o_job_va_khong_gia_confidence(db_session):
    user = _user(db_session, "bypass@example.com")
    job = _job(db_session, user)
    segment = _segment(db_session, job, "SPEAKER_00")
    segment.confidence = None
    db_session.commit()

    response = voice_service.bo_qua_do_tin_cay_stt(db_session, user.id, job.id)

    db_session.refresh(job)
    db_session.refresh(segment)
    assert response.stt_confidence_bypassed is True
    assert job.stt_confidence_bypassed is True
    assert segment.confidence is None


def test_bypass_stt_khong_cho_phep_chu_job_khac(db_session):
    owner = _user(db_session, "owner-bypass@example.com")
    attacker = _user(db_session, "attacker-bypass@example.com")
    job = _job(db_session, owner)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    with pytest.raises(NotFoundError):
        voice_service.bo_qua_do_tin_cay_stt(db_session, attacker.id, job.id)

    db_session.refresh(job)
    assert job.stt_confidence_bypassed is False


def test_khong_co_pcm_thi_chi_doi_ten_hien_thi(db_session, monkeypatch):
    user = _user(db_session)
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", _khong_co_pcm)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id, TranscriptEditRequest(speaker_names={"SPEAKER_00": "Anh Tiến"})
    )

    assert resp.segments[0].speaker_label == "Anh Tiến"
    assert resp.speaker_assignments == []

    seg = db_session.query(TranscriptSegment).filter_by(job_id=job.id).first()
    assert seg.speaker_person_id is None


def test_voiceprint_loi_thi_fallback_doi_hien_thi(db_session, monkeypatch):
    user = _user(db_session, "b@example.com")
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    def pcm_gia(job: AudioJob) -> object:
        return _pcm_gia()

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", pcm_gia)
    monkeypatch.setattr(voice_service, "_thu_noi_van_giong", _van_giong_that_bai)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id, TranscriptEditRequest(speaker_names={"SPEAKER_00": "Chị Lan"})
    )

    assert resp.segments[0].speaker_label == "Chị Lan"
    assert resp.speaker_assignments == []


def test_manual_override_clears_automatic_voice_suggestion(db_session, monkeypatch):
    user = _user(db_session, "manual-override@example.com")
    job = _job(db_session, user)
    suggested = Person(full_name="Nguyễn Đức Hải", embedding=None, voiceprint_sample_count=1)
    db_session.add(suggested)
    db_session.flush()
    segment = _segment(db_session, job, "SPEAKER_00")
    segment.speaker_suggested_person_id = suggested.id
    segment.speaker_match_confidence = 0.91
    db_session.commit()
    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", _khong_co_pcm)

    response = voice_service.update_transcript(
        db_session,
        user.id,
        job.id,
        TranscriptEditRequest(speaker_names={"SPEAKER_00": "Nguyễn Công Hoàng"}),
    )

    db_session.refresh(segment)
    assert response.segments[0].speaker_label == "Nguyễn Công Hoàng"
    assert segment.speaker_suggested_person_id is None
    assert segment.speaker_match_confidence is None
    assert segment.speaker_person_id is None


def test_get_transcript_exposes_voice_suggestion_to_editor(db_session):
    user = _user(db_session, "suggestion-dto@example.com")
    job = _job(db_session, user)
    person = Person(full_name="Phạm Thị Thanh Mai", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.flush()
    segment = _segment(db_session, job, "SPEAKER_02")
    segment.speaker_suggested_person_id = person.id
    segment.speaker_match_confidence = 0.84
    db_session.commit()

    response = voice_service.get_transcript(db_session, user.id, job.id)

    assert response.segments[0].suggested_person_id == person.id
    assert response.segments[0].suggested_name == "Phạm Thị Thanh Mai"
    assert response.segments[0].speaker_match_confidence == 0.84
    assert response.segments[0].speaker_match_status == "high_confidence"


def test_voiceprint_thanh_cong_thi_ghi_person_id_va_tra_ve_assignment(db_session, monkeypatch):
    user = _user(db_session, "c@example.com")
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    person = Person(full_name="Anh Tiến", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.flush()
    gia_lap = GanNhanKetQua(
        person=person,
        auto_assigned=True,
        candidates=[PersonCandidate(person_id=person.id, full_name="Anh Tiến", similarity=0.9)],
    )

    def pcm_gia(job: AudioJob) -> object:
        return _pcm_gia()

    def van_giong_thanh_cong(db, user_id, pcm, segs, ten) -> GanNhanKetQua:
        return gia_lap

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", pcm_gia)
    monkeypatch.setattr(voice_service, "_thu_noi_van_giong", van_giong_thanh_cong)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id, TranscriptEditRequest(speaker_names={"SPEAKER_00": "Anh Tiến"})
    )

    assert resp.segments[0].speaker_label == "Anh Tiến"
    assert len(resp.speaker_assignments) == 1
    gan = resp.speaker_assignments[0]
    assert gan.speaker_label == "SPEAKER_00"
    assert gan.assigned_person_id == person.id
    assert gan.auto_assigned is True
    assert len(gan.candidates) == 1

    seg = db_session.query(TranscriptSegment).filter_by(job_id=job.id).first()
    assert seg.speaker_person_id == person.id


def test_hai_nhan_khac_nhau_xu_ly_doc_lap(db_session, monkeypatch):
    user = _user(db_session, "d@example.com")
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00", start_ms=0)
    _segment(db_session, job, "SPEAKER_01", start_ms=5000)
    db_session.commit()

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", _khong_co_pcm)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id,
        TranscriptEditRequest(speaker_names={"SPEAKER_00": "Anh Tiến", "SPEAKER_01": "Chị Lan"}),
    )

    nhan_theo_ten = {s.speaker_label for s in resp.segments}
    assert nhan_theo_ten == {"Anh Tiến", "Chị Lan"}


def test_sua_noi_dung_van_hoat_dong_binh_thuong(db_session):
    user = _user(db_session, "e@example.com")
    job = _job(db_session, user)
    seg = _segment(db_session, job, None)
    db_session.commit()

    resp = voice_service.update_transcript(
        db_session, user.id, job.id,
        TranscriptEditRequest(segments=[SegmentTextEdit(id=seg.id, text="nội dung đã sửa")]),
    )

    assert resp.segments[0].text == "nội dung đã sửa"
