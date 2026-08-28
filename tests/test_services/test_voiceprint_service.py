"""Kiểm `VoiceprintMatcher`/`PersonMergeService`.

`persons.embedding` là `pgvector.Vector.with_variant(Text(), "sqlite")` — SQLite không bind
được `list[float]` (đã kiểm chứng thật, cùng bug đã gặp với `facts.embedding`/
`user_profiles.interests`). Theo đúng quy ước `test_facts.py` đã dùng cho `facts.embedding`:
KHÔNG ghi vector thật xuống SQLite. Toán cosine/trung bình chạy kiểm bằng unit test thuần
Python (không qua DB); phần chạm DB (tenant isolation, reassign, xoá) dùng `embedding=None`.
"""

import uuid

import pytest

from src.core.exceptions import BadRequestError, NotFoundError
from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, Person, TranscriptSegment, User
from src.services.voiceprint_service import (
    PersonCandidate,
    PersonMergeService,
    VoiceprintMatcher,
    _nguon_person_thuoc_ve_user,
)


def _user(db, email: str) -> User:
    u = User(email=email, full_name=email, role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def _job(db, user: User) -> AudioJob:
    job = AudioJob(user_id=user.id, title="J", status=AudioJobStatus.DONE, source_object_key="audio/x.mp3")
    db.add(job)
    db.flush()
    return job


def _person(db, ten: str, *, sample_count: int = 0) -> Person:
    p = Person(full_name=ten, embedding=None, voiceprint_sample_count=sample_count)
    db.add(p)
    db.flush()
    return p


def _gan_speaker(db, job: AudioJob, person: Person, nhan: str = "SPEAKER_00") -> TranscriptSegment:
    seg = TranscriptSegment(
        job_id=job.id, start_ms=0, end_ms=1000, text_raw="x",
        speaker_label=nhan, speaker_person_id=person.id,
    )
    db.add(seg)
    db.flush()
    return seg


# --------------------------------------------------------------- toán thuần (không DB)


def test_cosine_giong_het_thi_bang_1():
    assert VoiceprintMatcher._cosine([1.0, 0.0, 0.0], [1.0, 0.0, 0.0]) == pytest.approx(1.0)


def test_cosine_vuong_goc_thi_bang_0():
    assert VoiceprintMatcher._cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_cosine_vector_khong_thi_tra_0_khong_chia_cho_0():
    assert VoiceprintMatcher._cosine([0.0, 0.0], [1.0, 2.0]) == 0.0


def test_trung_binh_dong_lan_dau_nhan_thang_embedding_moi(db_session):
    matcher = VoiceprintMatcher(db_session, uuid.uuid4())
    person = Person(full_name="A", embedding=None, voiceprint_sample_count=0)

    matcher._cap_nhat_trung_binh_dong(person, [1.0, 2.0, 3.0])

    assert person.embedding == [1.0, 2.0, 3.0]
    assert person.voiceprint_sample_count == 1


def test_trung_binh_dong_co_trong_so_theo_so_lan_da_cong(db_session):
    matcher = VoiceprintMatcher(db_session, uuid.uuid4())
    person = Person(full_name="A", embedding=[0.0, 0.0], voiceprint_sample_count=3)

    matcher._cap_nhat_trung_binh_dong(person, [4.0, 4.0])

    # (0*3 + 4) / 4 = 1.0 cho mỗi chiều — 3 lần cũ kéo trung bình về gần 0 hơn
    assert person.embedding == pytest.approx([1.0, 1.0])
    assert person.voiceprint_sample_count == 4


def test_gop_embedding_ca_hai_deu_none_thi_none():
    a = Person(full_name="A", embedding=None, voiceprint_sample_count=0)
    b = Person(full_name="B", embedding=None, voiceprint_sample_count=0)
    assert PersonMergeService._gop_embedding(a, b) is None


def test_gop_embedding_mot_ben_none_thi_lay_ben_con_lai():
    a = Person(full_name="A", embedding=None, voiceprint_sample_count=0)
    b = Person(full_name="B", embedding=[1.0, 2.0], voiceprint_sample_count=1)
    assert PersonMergeService._gop_embedding(a, b) == [1.0, 2.0]


def test_gop_embedding_ca_hai_co_thi_trung_binh_co_trong_so():
    a = Person(full_name="A", embedding=[0.0, 0.0], voiceprint_sample_count=1)
    b = Person(full_name="B", embedding=[4.0, 4.0], voiceprint_sample_count=3)
    # (0*1 + 4*3)/4 = 3.0 — person b enroll nhiều hơn kéo về phía b nhiều hơn
    assert PersonMergeService._gop_embedding(a, b) == pytest.approx([3.0, 3.0])


# --------------------------------------------------------------- tenant isolation (DB thật)


def test_tim_ung_vien_khong_lo_person_cua_user_khac(db_session):
    alice = _user(db_session, "alice@example.com")
    bob = _user(db_session, "bob@example.com")
    job_alice = _job(db_session, alice)
    job_bob = _job(db_session, bob)
    p_alice = _person(db_session, "Anh Tiến (của Alice)")
    p_bob = _person(db_session, "Anh Tiến (của Bob)")
    _gan_speaker(db_session, job_alice, p_alice)
    _gan_speaker(db_session, job_bob, p_bob)
    db_session.commit()

    ung_vien_alice = list(
        db_session.execute(_nguon_person_thuoc_ve_user(db_session, alice.id)).scalars()
    )

    assert [p.id for p in ung_vien_alice] == [p_alice.id]
    assert p_bob.id not in [p.id for p in ung_vien_alice]


def test_goi_y_persisted_giu_profile_trong_pham_vi_user(db_session):
    alice = _user(db_session, "suggestion-owner@example.com")
    job = _job(db_session, alice)
    person = _person(db_session, "Phạm Thị Thanh Mai", sample_count=1)
    segment = _gan_speaker(db_session, job, person)
    segment.speaker_person_id = None
    segment.speaker_suggested_person_id = person.id
    db_session.commit()

    people = list(db_session.scalars(_nguon_person_thuoc_ve_user(db_session, alice.id)))

    assert [candidate.id for candidate in people] == [person.id]


def _khong_ghi_that() -> None:
    """Thay `Session.flush`/`commit` — object Python vẫn đổi state thật, chỉ né vòng ghi
    xuống SQLite (nơi không bind được `list[float]` vào cột Vector-Text-variant)."""


def test_gan_nhan_khong_ung_vien_thi_tao_person_moi(db_session, monkeypatch):
    alice = _user(db_session, "alice3@example.com")
    matcher = VoiceprintMatcher(db_session, alice.id)

    def khong_co_ung_vien(embedding: list[float], *, top_k: int) -> list[PersonCandidate]:
        return []

    monkeypatch.setattr(matcher, "tim_ung_vien", khong_co_ung_vien)
    monkeypatch.setattr(db_session, "flush", _khong_ghi_that)

    ket_qua = matcher.gan_nhan(embedding=[1.0, 0.0], ten_nguoi_dung_go="Anh Tiến")

    assert ket_qua.auto_assigned is False
    assert ket_qua.person.full_name == "Anh Tiến"
    assert ket_qua.person.voiceprint_sample_count == 1
    assert ket_qua.candidates == []


def test_gan_nhan_ung_vien_duoi_nguong_thi_tao_person_moi(db_session, monkeypatch):
    alice = _user(db_session, "alice4@example.com")
    matcher = VoiceprintMatcher(db_session, alice.id)
    ung_vien_yeu = [PersonCandidate(person_id=uuid.uuid4(), full_name="Ai đó", similarity=0.4)]

    def ung_vien_duoi_nguong(embedding: list[float], *, top_k: int) -> list[PersonCandidate]:
        return ung_vien_yeu

    monkeypatch.setattr(matcher, "tim_ung_vien", ung_vien_duoi_nguong)
    monkeypatch.setattr(db_session, "flush", _khong_ghi_that)

    ket_qua = matcher.gan_nhan(embedding=[1.0, 0.0], ten_nguoi_dung_go="Chị Lan")

    assert ket_qua.auto_assigned is False
    assert ket_qua.person.full_name == "Chị Lan"
    assert ket_qua.candidates == ung_vien_yeu, "vẫn trả ứng viên để FE cho chọn lại dù không tự gán"


def test_gan_nhan_ung_vien_dat_nguong_thi_tu_gan_va_cap_nhat_trung_binh(db_session, monkeypatch):
    alice = _user(db_session, "alice5@example.com")
    existing = _person(db_session, "Anh Tiến", sample_count=2)
    monkeypatch.setattr(db_session, "flush", _khong_ghi_that)
    existing.embedding = [1.0, 1.0]

    matcher = VoiceprintMatcher(db_session, alice.id)
    ung_vien_manh = [PersonCandidate(person_id=existing.id, full_name="Anh Tiến", similarity=0.9)]

    def ung_vien_dat_nguong(embedding: list[float], *, top_k: int) -> list[PersonCandidate]:
        return ung_vien_manh

    monkeypatch.setattr(matcher, "tim_ung_vien", ung_vien_dat_nguong)

    ket_qua = matcher.gan_nhan(embedding=[4.0, 4.0], ten_nguoi_dung_go="Anh Tiến")

    assert ket_qua.auto_assigned is True
    assert ket_qua.person.id == existing.id
    assert ket_qua.person.voiceprint_sample_count == 3
    # (1*2 + 4)/3 = 2.0
    assert ket_qua.person.embedding == pytest.approx([2.0, 2.0])


def test_ten_nguoi_dung_khac_goi_y_thi_khong_tu_gan_profile_cu(db_session, monkeypatch):
    alice = _user(db_session, "manual-wins@example.com")
    existing = _person(db_session, "Nguyễn Đức Hải", sample_count=2)
    monkeypatch.setattr(db_session, "flush", _khong_ghi_that)
    existing.embedding = [1.0, 1.0]
    matcher = VoiceprintMatcher(db_session, alice.id)
    candidate = PersonCandidate(
        person_id=existing.id,
        full_name=existing.full_name,
        similarity=0.92,
    )
    monkeypatch.setattr(matcher, "tim_ung_vien", lambda *_args, **_kwargs: [candidate])

    result = matcher.gan_nhan(
        embedding=[1.0, 1.0],
        ten_nguoi_dung_go="Nguyễn Công Hoàng",
    )

    assert result.auto_assigned is False
    assert result.person.id != existing.id
    assert result.person.full_name == "Nguyễn Công Hoàng"
    assert existing.voiceprint_sample_count == 2


# --------------------------------------------------------------- PersonMergeService (DB thật)


def test_gop_reassign_transcript_segments_va_xoa_duplicate(db_session):
    alice = _user(db_session, "alice6@example.com")
    job = _job(db_session, alice)
    primary = _person(db_session, "Anh Tiến", sample_count=2)
    duplicate = _person(db_session, "anh tien (giọng mic kém)", sample_count=1)
    _gan_speaker(db_session, job, primary, "SPEAKER_00")
    seg = _gan_speaker(db_session, job, duplicate, "SPEAKER_01")
    db_session.commit()

    service = PersonMergeService(db_session)
    ket_qua = service.gop(alice.id, primary.id, duplicate.id)

    assert ket_qua.id == primary.id
    assert ket_qua.voiceprint_sample_count == 3
    db_session.refresh(seg)
    assert seg.speaker_person_id == primary.id
    assert db_session.get(Person, duplicate.id) is None


def test_gop_tu_gop_voi_chinh_no_bi_tu_choi(db_session):
    alice = _user(db_session, "alice7@example.com")
    job = _job(db_session, alice)
    p = _person(db_session, "A")
    _gan_speaker(db_session, job, p)
    db_session.commit()

    with pytest.raises(BadRequestError):
        PersonMergeService(db_session).gop(alice.id, p.id, p.id)


def test_gop_person_cua_nguoi_khac_tra_404(db_session):
    alice = _user(db_session, "alice8@example.com")
    bob = _user(db_session, "bob2@example.com")
    job_alice = _job(db_session, alice)
    job_bob = _job(db_session, bob)
    primary = _person(db_session, "A")
    cua_bob = _person(db_session, "B")
    _gan_speaker(db_session, job_alice, primary)
    _gan_speaker(db_session, job_bob, cua_bob)
    db_session.commit()

    with pytest.raises(NotFoundError):
        PersonMergeService(db_session).gop(alice.id, primary.id, cua_bob.id)
