"""Kiểm `_ghi_transcript` gán `confidence`/`needs_review` đúng theo `ConfidenceScorer`,
và `voice_service.co_doan_can_xem_lai`/`set_for_contract` (HITL #1, cổng cho summarize).
"""

from src.agents.formatting import Block, Segment, Transcript
from src.config import Settings
from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, Person, TranscriptSegment, User
from src.services import voice_service
from src.services.audio_pipeline_service import _ghi_transcript, _transcribe, _xoa_transcript

_NGUONG_TEST = Settings(stt_confidence_threshold=0.55)


def _settings_test() -> Settings:
    return _NGUONG_TEST


def _user(db) -> User:
    u = User(email="tk@example.com", full_name="Thư Ký", role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def _job(db, user: User, for_contract: bool = False) -> AudioJob:
    job = AudioJob(
        user_id=user.id,
        title="Họp",
        status=AudioJobStatus.DONE,
        source_object_key="audio/x.mp3",
        for_contract=for_contract,
    )
    db.add(job)
    db.flush()
    return job


def _transcript(job: AudioJob, *confidences: float | None) -> Transcript:
    segs = [
        Segment(
            id=f"S{i}", start_ms=i * 1000, end_ms=i * 1000 + 900,
            text_raw=f"đoạn {i}", confidence=c,
        )
        for i, c in enumerate(confidences)
    ]
    return Transcript(
        source_type="audio_job", source_id=str(job.id), title=job.title,
        total_duration_sec=len(confidences),
        blocks=[Block(id="B1", header="Toàn bộ", start_ms=0, end_ms=len(confidences) * 1000, segments=segs)],
    )


def test_ghi_transcript_danh_dau_needs_review_dung_theo_nguong(db_session, monkeypatch):
    monkeypatch.setattr(
        "src.services.audio_pipeline_service.get_settings", _settings_test
    )
    user = _user(db_session)
    job = _job(db_session, user)
    tr = _transcript(job, 0.90, 0.30, None)
    db_session.commit()

    _ghi_transcript(db_session, job, tr)
    db_session.commit()

    rows = {
        r.text_raw: r
        for r in db_session.query(TranscriptSegment).filter_by(job_id=job.id).all()
    }
    assert rows["đoạn 0"].confidence == 0.90
    assert rows["đoạn 0"].needs_review is False
    assert rows["đoạn 1"].confidence == 0.30
    assert rows["đoạn 1"].needs_review is True
    assert rows["đoạn 2"].confidence is None
    assert rows["đoạn 2"].needs_review is False


def test_co_doan_can_xem_lai_true_khi_con_needs_review(db_session, monkeypatch):
    monkeypatch.setattr(
        "src.services.audio_pipeline_service.get_settings", _settings_test
    )
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    tr = _transcript(job, 0.90, 0.10)
    db_session.commit()
    _ghi_transcript(db_session, job, tr)
    db_session.commit()

    assert voice_service.co_doan_can_xem_lai(db_session, job.id) is True


def test_co_doan_can_xem_lai_false_khi_het_needs_review(db_session, monkeypatch):
    monkeypatch.setattr(
        "src.services.audio_pipeline_service.get_settings", _settings_test
    )
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    tr = _transcript(job, 0.90, 0.95)
    db_session.commit()
    _ghi_transcript(db_session, job, tr)
    db_session.commit()

    assert voice_service.co_doan_can_xem_lai(db_session, job.id) is False


def test_set_for_contract_bat_tat(db_session):
    user = _user(db_session)
    job = _job(db_session, user, for_contract=False)
    db_session.commit()

    resp = voice_service.set_for_contract(db_session, user.id, job.id, True)
    assert resp.for_contract is True

    resp2 = voice_service.set_for_contract(db_session, user.id, job.id, False)
    assert resp2.for_contract is False


def test_chay_lai_stt_thu_hoi_bypass_cua_transcript_cu(db_session):
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    job.stt_confidence_bypassed = True
    db_session.add(
        TranscriptSegment(
            job_id=job.id,
            start_ms=0,
            end_ms=1000,
            text_raw="Transcript cũ",
            confidence=None,
        )
    )
    db_session.commit()

    _xoa_transcript(db_session, job)
    db_session.commit()

    db_session.refresh(job)
    assert job.stt_confidence_bypassed is False
    assert db_session.query(TranscriptSegment).filter_by(job_id=job.id).count() == 0


def test_retranscribe_invokes_identity_matching_with_prior_profiles(db_session, monkeypatch):
    user = _user(db_session)
    job = _job(db_session, user)
    person = Person(full_name="Nguyễn Đức Hải", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.flush()
    old_segment = TranscriptSegment(
        job_id=job.id,
        start_ms=0,
        end_ms=4_000,
        text_raw="old",
        speaker_label="SPEAKER_00",
        speaker_person_id=person.id,
    )
    db_session.add(old_segment)
    db_session.commit()
    captured = {}

    monkeypatch.setattr(
        "src.services.audio_pipeline_service._tai_ve_tam",
        lambda _key: "source.mp3",
    )
    monkeypatch.setattr(
        "src.services.audio_pipeline_service._chay_stt",
        lambda *_args: ([{
            "text": "new",
            "start": 0.0,
            "duration": 4.0,
            "speaker_label": "SPEAKER_07",
            "confidence": 0.9,
        }], 4.0),
    )
    monkeypatch.setattr("src.services.audio_pipeline_service.os.unlink", lambda _path: None)

    def fake_suggest(db, user_id, job_id, audio_path, *, prior_person_ids):
        captured.update(
            db=db,
            user_id=user_id,
            job_id=job_id,
            audio_path=audio_path,
            prior_person_ids=prior_person_ids,
        )
        return 1

    monkeypatch.setattr(
        "src.services.speaker_identity_service.suggest_identities_for_job",
        fake_suggest,
    )

    _transcribe(db_session, job)

    assert captured["user_id"] == user.id
    assert captured["job_id"] == job.id
    assert captured["audio_path"] == "source.mp3"
    assert captured["prior_person_ids"] == {person.id}


# ---------------------------------------------------------------------------
# Lối thoát HITL #1 — không có thì cổng 409 khoá bước tóm tắt vĩnh viễn
# ---------------------------------------------------------------------------


def test_sua_doan_thi_ha_co_needs_review(db_session, monkeypatch):
    """REGRESSION: sửa nội dung đoạn PHẢI hạ `needs_review` của chính đoạn đó.

    Trước bản vá, `update_transcript` chỉ ghi `text_cleaned` -> cờ vẫn True -> cổng 409 chặn
    tóm tắt mãi mãi dù người dùng đã sửa đúng. Chính hành động sửa LÀ xác nhận của con người.
    """
    from src.models.voice import SegmentTextEdit, TranscriptEditRequest

    monkeypatch.setattr(
        "src.services.audio_pipeline_service.get_settings", _settings_test
    )
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    tr = _transcript(job, 0.10, 0.95)
    db_session.commit()
    _ghi_transcript(db_session, job, tr)
    db_session.commit()

    assert voice_service.co_doan_can_xem_lai(db_session, job.id) is True
    can_sua = (
        db_session.query(TranscriptSegment)
        .filter(TranscriptSegment.job_id == job.id, TranscriptSegment.needs_review.is_(True))
        .one()
    )

    voice_service.update_transcript(
        db_session,
        user.id,
        job.id,
        TranscriptEditRequest(
            segments=[SegmentTextEdit(id=can_sua.id, text="Cloudflare R2")]
        ),
    )

    db_session.refresh(can_sua)
    assert can_sua.needs_review is False
    assert can_sua.text_cleaned == "Cloudflare R2"
    assert voice_service.co_doan_can_xem_lai(db_session, job.id) is False


def test_xac_nhan_hang_loat_ha_het_co(db_session, monkeypatch):
    monkeypatch.setattr(
        "src.services.audio_pipeline_service.get_settings", _settings_test
    )
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    tr = _transcript(job, 0.10, 0.20, 0.95)
    db_session.commit()
    _ghi_transcript(db_session, job, tr)
    db_session.commit()

    so_da_xac_nhan = voice_service.xac_nhan_het_doan_can_xem_lai(db_session, user.id, job.id)

    assert so_da_xac_nhan == 2  # chỉ 2 đoạn dưới ngưỡng, không đụng đoạn đã đạt
    assert voice_service.co_doan_can_xem_lai(db_session, job.id) is False


def test_xac_nhan_hang_loat_khong_dung_noi_dung_goc(db_session, monkeypatch):
    """"Đã xem và chấp nhận nguyên văn" — KHÔNG được ghi đè text_cleaned/text_raw."""
    monkeypatch.setattr(
        "src.services.audio_pipeline_service.get_settings", _settings_test
    )
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    tr = _transcript(job, 0.10)
    db_session.commit()
    _ghi_transcript(db_session, job, tr)
    db_session.commit()

    seg = db_session.query(TranscriptSegment).filter_by(job_id=job.id).one()
    raw_truoc = seg.text_raw

    voice_service.xac_nhan_het_doan_can_xem_lai(db_session, user.id, job.id)

    db_session.refresh(seg)
    assert seg.text_raw == raw_truoc
    assert seg.needs_review is False
