"""Focused cross-file voiceprint suggestion tests with model/audio boundaries stubbed."""

import numpy as np

from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, Person, TranscriptSegment, User
from src.services import speaker_identity_service as service
from src.services.voiceprint_service import PersonCandidate, VoiceprintMatcher


def _user(db, email="identity@example.com"):
    user = User(email=email, full_name="Secretary", role=UserRole.USER, is_active=True)
    db.add(user)
    db.flush()
    return user


def _job(db, user, title):
    job = AudioJob(
        user_id=user.id,
        title=title,
        status=AudioJobStatus.DONE,
        source_object_key=f"audio/{title}.mp3",
    )
    db.add(job)
    db.flush()
    return job


def _segment(db, job, label, *, person=None, start_ms=0, end_ms=4_000):
    segment = TranscriptSegment(
        job_id=job.id,
        start_ms=start_ms,
        end_ms=end_ms,
        text_raw="speech",
        speaker_label=label,
        speaker_person_id=person.id if person else None,
    )
    db.add(segment)
    db.flush()
    return segment


def _stub_model(monkeypatch, candidates):
    monkeypatch.setattr(service, "mo_hinh_san_sang", lambda: True)
    monkeypatch.setattr(
        service.SpeakerEmbeddingExtractor,
        "trich_embedding",
        lambda *_args, **_kwargs: [1.0, 0.0],
    )
    monkeypatch.setattr(
        VoiceprintMatcher,
        "tim_ung_vien",
        lambda *_args, **_kwargs: candidates,
    )


def test_second_job_gets_existing_person_as_suggestion(db_session, monkeypatch):
    user = _user(db_session)
    first = _job(db_session, user, "HopQuocHoi")
    second = _job(db_session, user, "HopQuocHoi15-30")
    person = Person(full_name="Nguyễn Đức Hải", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.flush()
    _segment(db_session, first, "SPEAKER_00", person=person)
    target = _segment(db_session, second, "SPEAKER_03")
    db_session.commit()
    _stub_model(
        monkeypatch,
        [PersonCandidate(person_id=person.id, full_name=person.full_name, similarity=0.86)],
    )

    assert service.suggest_identities_from_pcm(
        db_session,
        user.id,
        second.id,
        np.ones(64_000),
    ) == 1
    db_session.refresh(target)
    assert target.speaker_suggested_person_id == person.id
    assert target.speaker_match_confidence == 0.86
    assert target.speaker_person_id is None


def test_low_similarity_stays_anonymous(db_session, monkeypatch):
    user = _user(db_session, "low@example.com")
    job = _job(db_session, user, "low")
    target = _segment(db_session, job, "SPEAKER_00")
    person = Person(full_name="Different", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.commit()
    _stub_model(
        monkeypatch,
        [PersonCandidate(person_id=person.id, full_name=person.full_name, similarity=0.40)],
    )

    assert service.suggest_identities_from_pcm(
        db_session,
        user.id,
        job.id,
        np.ones(64_000),
    ) == 0
    db_session.refresh(target)
    assert target.speaker_suggested_person_id is None


def test_near_tied_profiles_are_not_chosen(db_session, monkeypatch):
    user = _user(db_session, "tie@example.com")
    job = _job(db_session, user, "tie")
    target = _segment(db_session, job, "SPEAKER_00")
    first = Person(full_name="A", embedding=None, voiceprint_sample_count=1)
    second = Person(full_name="B", embedding=None, voiceprint_sample_count=1)
    db_session.add_all([first, second])
    db_session.commit()
    _stub_model(monkeypatch, [
        PersonCandidate(person_id=first.id, full_name="A", similarity=0.82),
        PersonCandidate(person_id=second.id, full_name="B", similarity=0.80),
    ])

    assert service.suggest_identities_from_pcm(
        db_session,
        user.id,
        job.id,
        np.ones(64_000),
    ) == 0
    db_session.refresh(target)
    assert target.speaker_suggested_person_id is None


def test_same_file_local_label_does_not_create_identity(db_session, monkeypatch):
    user = _user(db_session, "labels@example.com")
    first = _job(db_session, user, "first")
    second = _job(db_session, user, "second")
    _segment(db_session, first, "SPEAKER_00")
    target = _segment(db_session, second, "SPEAKER_00")
    db_session.commit()
    _stub_model(monkeypatch, [])

    assert service.suggest_identities_from_pcm(
        db_session,
        user.id,
        second.id,
        np.ones(64_000),
    ) == 0
    db_session.refresh(target)
    assert target.speaker_suggested_person_id is None


def test_short_speaker_is_not_embedded(db_session, monkeypatch):
    user = _user(db_session, "short@example.com")
    job = _job(db_session, user, "short")
    _segment(db_session, job, "SPEAKER_00", end_ms=500)
    db_session.commit()
    _stub_model(monkeypatch, [])
    monkeypatch.setattr(
        service.SpeakerEmbeddingExtractor,
        "trich_embedding",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not embed")),
    )

    assert service.suggest_identities_from_pcm(
        db_session,
        user.id,
        job.id,
        np.ones(16_000),
    ) == 0


def test_prior_profile_survives_retranscription_window(db_session, monkeypatch):
    user = _user(db_session, "retranscribe@example.com")
    job = _job(db_session, user, "retranscribed")
    target = _segment(db_session, job, "SPEAKER_07")
    person = Person(full_name="Phạm Thị Thanh Mai", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.commit()
    candidate = PersonCandidate(person_id=person.id, full_name=person.full_name, similarity=0.88)
    _stub_model(monkeypatch, [])
    monkeypatch.setattr(
        service,
        "_merge_prior_candidates",
        lambda *_args, **_kwargs: [candidate],
    )

    assert service.suggest_identities_from_pcm(
        db_session,
        user.id,
        job.id,
        np.ones(64_000),
        prior_person_ids={person.id},
    ) == 1
    db_session.refresh(target)
    assert target.speaker_suggested_person_id == person.id
