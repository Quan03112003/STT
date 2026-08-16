"""Test POST /persons/merge — lưới an toàn thủ công gộp 2 person trùng (voiceprint)."""

import uuid

import pytest

from src.db.enums import AudioJobStatus
from src.db.models import AudioJob, Person, TranscriptSegment


async def _dang_ky(api, email: str = "thu.ky2@example.com") -> dict:
    resp = await api.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "matkhau-rat-manh", "full_name": "Thư Ký"},
    )
    body = resp.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _nguoi_gan_voi_job(db_session, user_id: str, ten: str, nhan: str) -> Person:
    job = AudioJob(
        user_id=uuid.UUID(user_id), title="J", status=AudioJobStatus.DONE, source_object_key="audio/x.mp3"
    )
    db_session.add(job)
    db_session.flush()

    person = Person(full_name=ten, embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.flush()

    seg = TranscriptSegment(
        job_id=job.id, start_ms=0, end_ms=1000, text_raw="x", speaker_label=nhan, speaker_person_id=person.id
    )
    db_session.add(seg)
    db_session.commit()
    return person


@pytest.mark.asyncio
async def test_gop_person_thanh_cong(api, db_session):
    headers, user_id = await _dang_ky(api)
    primary = _nguoi_gan_voi_job(db_session, user_id, "Anh Tiến", "SPEAKER_00")
    duplicate = _nguoi_gan_voi_job(db_session, user_id, "anh tien", "SPEAKER_01")

    resp = await api.post(
        "/api/v1/persons/merge",
        json={"primary_person_id": str(primary.id), "duplicate_person_id": str(duplicate.id)},
        headers=headers,
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == str(primary.id)
    assert body["voiceprint_sample_count"] == 2
    assert db_session.get(Person, duplicate.id) is None


@pytest.mark.asyncio
async def test_gop_tu_gop_voi_chinh_no_tra_loi_400(api, db_session):
    headers, user_id = await _dang_ky(api, "a2@example.com")
    p = _nguoi_gan_voi_job(db_session, user_id, "A", "SPEAKER_00")

    resp = await api.post(
        "/api/v1/persons/merge",
        json={"primary_person_id": str(p.id), "duplicate_person_id": str(p.id)},
        headers=headers,
    )

    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_khong_the_gop_person_cua_nguoi_khac(api, db_session):
    headers_a, user_a = await _dang_ky(api, "b2@example.com")
    _headers_b, user_b = await _dang_ky(api, "c2@example.com")
    primary = _nguoi_gan_voi_job(db_session, user_a, "A", "SPEAKER_00")
    cua_b = _nguoi_gan_voi_job(db_session, user_b, "B", "SPEAKER_00")

    resp = await api.post(
        "/api/v1/persons/merge",
        json={"primary_person_id": str(primary.id), "duplicate_person_id": str(cua_b.id)},
        headers=headers_a,
    )

    assert resp.status_code == 404, "404 chứ không phải 403 — không lộ việc person có tồn tại"
