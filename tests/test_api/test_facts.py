"""Test PATCH /facts/{id} — duyệt fact Human-in-the-loop (docs/architecture/18 §1.6)."""

import uuid

import pytest

from src.db.enums import AudioJobStatus, FactSourceType, FactType
from src.db.models import AudioJob, Fact, User


async def _dang_ky(api, email: str = "thu.ky@example.com") -> dict:
    resp = await api.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "matkhau-rat-manh", "full_name": "Thư Ký"},
    )
    body = resp.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _tao_job_va_fact(db_session, user_id: str, *, needs_review: bool, review_fields: list[str]) -> Fact:
    job = AudioJob(
        user_id=uuid.UUID(user_id),
        title="Họp tuần",
        status=AudioJobStatus.DONE,
        source_object_key="audio/test.mp3",
    )
    db_session.add(job)
    db_session.flush()

    fact = Fact(
        type=FactType.COMMITMENT,
        content="Hoàn thành cầu Ngọc Hồi trong quý hai năm 2027.",
        due_date=None,
        confidence=1.0,
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        conversation_id=None,
        needs_review=needs_review,
        review_fields=review_fields,
    )
    db_session.add(fact)
    db_session.commit()
    db_session.refresh(fact)
    return fact


@pytest.mark.asyncio
async def test_duyet_fact_ha_co_va_giu_vector_neu_khong_doi_content(api, db_session):
    headers, user_id = await _dang_ky(api)
    fact = _tao_job_va_fact(db_session, user_id, needs_review=True, review_fields=["due_date"])

    resp = await api.patch(
        f"/api/v1/facts/{fact.id}",
        json={"content": fact.content, "due_date": "2027-06-30", "needs_review": False},
        headers=headers,
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["needs_review"] is False
    assert body["review_fields"] == []
    assert body["due_date"] == "2027-06-30"


@pytest.mark.asyncio
async def test_duyet_fact_sua_content_thi_goi_lai_embedding(api, db_session, monkeypatch):
    """Chỉ kiểm CÓ GỌI `gan_embedding_facts` hay không — không ghi vector thật xuống SQLite.

    `Fact.embedding` là pgvector `Vector.with_variant(Text(), "sqlite")`: SQLite không bind
    được `list[float]` (đã kiểm chứng thật khi debug §1.6/§1.7), giống lý do
    `tests/test_services/test_embedding.py` cũng né việc ghi vector thật vào DB.
    """
    headers, user_id = await _dang_ky(api)
    fact = _tao_job_va_fact(db_session, user_id, needs_review=True, review_fields=["due_date"])

    goi_lai: list[list] = []

    def _fake_gan_embedding_facts(db, facts):
        goi_lai.append(list(facts))

    monkeypatch.setattr("src.services.fact_service.gan_embedding_facts", _fake_gan_embedding_facts)

    resp = await api.patch(
        f"/api/v1/facts/{fact.id}",
        json={"content": "Nội dung đã sửa lại theo audio gốc.", "due_date": None, "needs_review": False},
        headers=headers,
    )

    assert resp.status_code == 200
    assert len(goi_lai) == 1 and len(goi_lai[0]) == 1, "chỉ re-embed khi content đổi"
    assert goi_lai[0][0].content == "Nội dung đã sửa lại theo audio gốc."


@pytest.mark.asyncio
async def test_duyet_fact_khong_doi_content_thi_khong_goi_embedding(api, db_session, monkeypatch):
    headers, user_id = await _dang_ky(api)
    fact = _tao_job_va_fact(db_session, user_id, needs_review=True, review_fields=["due_date"])

    goi_lai: list = []

    def _fake_gan_embedding_facts(db, facts):
        goi_lai.append(facts)

    monkeypatch.setattr("src.services.fact_service.gan_embedding_facts", _fake_gan_embedding_facts)

    resp = await api.patch(
        f"/api/v1/facts/{fact.id}",
        json={"content": fact.content, "due_date": None, "needs_review": False},
        headers=headers,
    )

    assert resp.status_code == 200
    assert goi_lai == [], "content không đổi thì không được gọi Modal — tốn tiền vô ích"


@pytest.mark.asyncio
async def test_khong_the_duyet_fact_cua_nguoi_khac(api, db_session):
    headers_a, user_a = await _dang_ky(api, "a@example.com")
    _headers_b, user_b = await _dang_ky(api, "b@example.com")
    fact = _tao_job_va_fact(db_session, user_b, needs_review=True, review_fields=["due_date"])

    resp = await api.patch(
        f"/api/v1/facts/{fact.id}",
        json={"content": "hack", "due_date": None, "needs_review": False},
        headers=headers_a,
    )

    assert resp.status_code == 404, "404 chứ không phải 403 — không lộ việc fact có tồn tại"


@pytest.mark.asyncio
async def test_fact_id_bia_tra_404(api):
    headers, _ = await _dang_ky(api)
    resp = await api.patch(
        f"/api/v1/facts/{uuid.uuid4()}",
        json={"content": "x", "due_date": None, "needs_review": False},
        headers=headers,
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_needs_review_true_bi_tu_choi_o_tang_schema(api, db_session):
    headers, user_id = await _dang_ky(api)
    fact = _tao_job_va_fact(db_session, user_id, needs_review=True, review_fields=["due_date"])

    resp = await api.patch(
        f"/api/v1/facts/{fact.id}",
        json={"content": "x", "due_date": None, "needs_review": True},
        headers=headers,
    )

    assert resp.status_code == 422, "needs_review=True không phải giá trị hợp lệ cho endpoint duyệt"
