"""Case BGE-Ranker sau retrieve — pytest dùng điểm từ vựng, không tải model."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from src.db.enums import AudioJobStatus, FactSourceType, FactType, UserRole
from src.db.models import AudioJob, Fact, User
from src.services import chat_service
from src.services.memory_chat_service import handle_rag_chat_with_memory
from src.services.memory_rerank import cham_diem_cap, rerank_facts
from src.services.retrieval import RetrievedFact


def _hit(content: str, score: float = 0.1) -> RetrievedFact:
    return RetrievedFact(
        id=uuid.uuid4(),
        type="info",
        content=content,
        score=score,
        confidence=1.0,
        source_type="audio_job",
        source_id=uuid.uuid4(),
        conversation_id=None,
        owner_user_id=None,
        due_date=None,
    )


def test_RR1_rong_va_mot_phan_tu():
    assert rerank_facts("postgres", []) == ([], "skip")
    mot = [_hit("Chốt Postgres")]
    out, nguon = rerank_facts("postgres", mot)
    assert out == mot
    assert nguon == "skip"


def test_RR2_postgres_len_truoc_mysql():
    mysql = _hit("Nhóm bàn về MySQL tuần trước", score=0.9)
    pg = _hit("Đã chốt dùng Postgres cho P-034", score=0.2)
    out, nguon = rerank_facts("đã chốt Postgres", [mysql, pg])
    assert nguon == "lexical"
    assert out[0].content == pg.content
    assert out[1].content == mysql.content


def test_RR3_cat_top_k():
    hits = [_hit(f"nội dung linh tinh {i}") for i in range(5)]
    hits.append(_hit("cam kết deadline tuần sau"))
    out, _ = rerank_facts("deadline cam kết", hits, top_k=2)
    assert len(out) == 2
    assert "deadline" in out[0].content


def test_RR4_cham_diem_cap_lexical():
    diem, nguon = cham_diem_cap("postgres", ["Chốt Postgres", "Nói chuyện cafe"])
    assert nguon == "lexical"
    assert diem[0] > diem[1]


@pytest.mark.asyncio
async def test_RR5_chat_f1_la_fact_khop_hon(db_session, monkeypatch):
    user = User(email="rr5@example.com", full_name="RR5", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.commit()
    job = AudioJob(
        user_id=user.id,
        title="j",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.flush()
    lech = Fact(
        type=FactType.INFO,
        content="Thảo luận chọn cafe họp team",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        needs_review=False,
        created_at=datetime.now(UTC),
    )
    khop = Fact(
        type=FactType.DECISION,
        content="Đã chốt dùng Postgres",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        needs_review=False,
        created_at=datetime.now(UTC),
    )
    db_session.add_all([lech, khop])
    db_session.commit()

    captured: dict = {}

    async def rw(msg: str, history: str = "") -> str:
        return msg

    async def tra_loi(query: str, facts_text: str, **kwargs) -> str:
        captured["facts"] = facts_text
        return "ok"

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "generate_rag_answer", tra_loi)

    result = await handle_rag_chat_with_memory(
        db_session,
        user.id,
        "đã chốt Postgres chưa?",
        conversation_id=None,
        job_id=job.id,
    )
    assert "rerank=lexical" in result.analysis or "rerank=skip" in result.analysis
    assert captured["facts"].index("Postgres") < captured["facts"].index("cafe")
    assert captured["facts"].startswith("[F1]")
