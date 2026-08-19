"""Case A-móc — chat gọi memory_router. Mock LLM, không sửa chat_service."""

from __future__ import annotations

import uuid

import pytest

from datetime import UTC, datetime

from src.db.enums import AudioJobStatus, FactSourceType, FactType, UserRole
from src.db.models import AudioJob, Fact, SummaryItem, TranscriptSegment, User
from src.services import chat_service
from src.services.memory_chat_service import handle_rag_chat_with_memory
from src.services.memory_install import install_memory_hooks
from src.services.memory_router import phan_loai_ngu_canh


def _user(db, email: str) -> User:
    user = User(email=email, full_name=email.split("@")[0], role=UserRole.USER, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _job(db, user: User) -> AudioJob:
    job = AudioJob(
        user_id=user.id,
        title="hop-db",
        source_object_key=f"audio/{uuid.uuid4()}.mp3",
        status=AudioJobStatus.DONE,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


@pytest.fixture
def _mock_llm(monkeypatch):
    captured: dict = {}

    async def rw(msg: str, history: str = "") -> str:
        captured["history"] = history
        return msg

    async def tra_loi(query: str, facts_text: str, **kwargs) -> str:
        captured["query"] = query
        captured["facts"] = facts_text
        captured["ctx"] = kwargs.get("conversation_context", "")
        captured["chi_mot_file"] = kwargs.get("chi_mot_file")
        return "tra-loi-gia"

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "generate_rag_answer", tra_loi)
    return captured


def test_M0_hybrid_tom_tat_file_da_chot():
    assert (
        phan_loai_ngu_canh("tóm tắt file này", job_id=uuid.uuid4(), conversation_id=None)
        == "hybrid"
    )


@pytest.mark.asyncio
async def test_M1_hybrid_tom_tat_file_dua_summary_vao_prompt(db_session, _mock_llm):
    chu = _user(db_session, "m1@example.com")
    job = _job(db_session, chu)
    db_session.add(
        SummaryItem(
            job_id=job.id,
            order_index=0,
            topic="Database",
            content="Tranh luận Postgres vs MySQL",
            confidence=1.0,
        )
    )
    db_session.commit()

    result = await handle_rag_chat_with_memory(
        db_session,
        chu.id,
        "tóm tắt file này",
        conversation_id=None,
        job_id=job.id,
    )
    assert result.response == "tra-loi-gia"
    assert "memory=hybrid" in result.analysis
    assert "TOM TAT CUOC HOP/FILE" in _mock_llm["ctx"]
    assert "Postgres" in _mock_llm["ctx"]
    assert _mock_llm["chi_mot_file"] is True
    assert _mock_llm["history"] == ""


@pytest.mark.asyncio
async def test_M2_semantic_chot_khong_nhet_tom_tat(db_session, _mock_llm):
    chu = _user(db_session, "m2@example.com")
    job = _job(db_session, chu)
    db_session.add(
        SummaryItem(
            job_id=job.id,
            order_index=0,
            topic="Ẩn",
            content="Không được lọt khi hỏi đã chốt",
            confidence=1.0,
        )
    )
    db_session.commit()

    result = await handle_rag_chat_with_memory(
        db_session,
        chu.id,
        "đã chốt những gì?",
        conversation_id=None,
        job_id=job.id,
    )
    assert "memory=semantic" in result.analysis
    assert "Chưa có sự kiện" in result.response
    assert "TOM TAT CUOC HOP/FILE" not in _mock_llm.get("ctx", "")
    assert "query" not in _mock_llm


@pytest.mark.asyncio
async def test_M3_episodic_lay_cua_so_khong_hay(db_session, _mock_llm):
    chu = _user(db_session, "m3@example.com")
    job = _job(db_session, chu)
    db_session.add(
        TranscriptSegment(
            job_id=job.id,
            chunk_index=0,
            start_ms=1000,
            end_ms=2000,
            text_raw="hãy.",
            text_cleaned="hãy.",
            speaker_label="A",
        )
    )
    db_session.add(
        TranscriptSegment(
            job_id=job.id,
            chunk_index=0,
            start_ms=180_000,
            end_ms=184_000,
            text_raw="Mọi người tranh luận chọn database Postgres",
            text_cleaned="Mọi người tranh luận chọn database Postgres",
            speaker_label="Nam",
        )
    )
    db_session.commit()

    result = await handle_rag_chat_with_memory(
        db_session,
        chu.id,
        "hôm đó tranh luận database thế nào?",
        conversation_id=None,
        job_id=job.id,
    )
    assert "memory=episodic" in result.analysis
    assert "DOAN GAN CAU HOI" in _mock_llm["ctx"]
    assert "database" in _mock_llm["ctx"].lower()
    assert "hãy." not in _mock_llm["ctx"]


@pytest.mark.asyncio
async def test_M4_hybrid_khong_fact_van_tra_loi_tu_summary(db_session, _mock_llm):
    chu = _user(db_session, "m4@example.com")
    job = _job(db_session, chu)
    db_session.add(
        SummaryItem(
            job_id=job.id,
            order_index=0,
            topic="Overview",
            content="File nói về cảm biến IOT",
            confidence=1.0,
        )
    )
    db_session.commit()

    result = await handle_rag_chat_with_memory(
        db_session,
        chu.id,
        "tóm tắt file này",
        conversation_id=None,
        job_id=job.id,
    )
    assert result.response == "tra-loi-gia"
    assert "Chưa có sự kiện" not in result.response
    assert "IOT" in _mock_llm["ctx"]


@pytest.mark.asyncio
async def test_M5_user_khac_khong_thay_summary(db_session, _mock_llm):
    chu = _user(db_session, "m5a@example.com")
    khac = _user(db_session, "m5b@example.com")
    job = _job(db_session, chu)
    db_session.add(
        SummaryItem(
            job_id=job.id,
            order_index=0,
            topic="Bí mật",
            content="Ngân sách 50 triệu",
            confidence=1.0,
        )
    )
    db_session.commit()

    from src.core.exceptions import NotFoundError

    with pytest.raises(NotFoundError):
        await handle_rag_chat_with_memory(
            db_session,
            khac.id,
            "tóm tắt file này",
            conversation_id=None,
            job_id=job.id,
        )


@pytest.mark.asyncio
async def test_M6_hook_handle_chat_di_qua_memory(db_session, _mock_llm):
    install_memory_hooks()
    chu = _user(db_session, "m6@example.com")
    job = _job(db_session, chu)
    db_session.add(
        SummaryItem(
            job_id=job.id,
            order_index=0,
            topic="Hook",
            content="Nội dung hook",
            confidence=1.0,
        )
    )
    db_session.commit()

    result = await chat_service.handle_chat(
        "tóm tắt file này",
        db=db_session,
        user_id=chu.id,
        job_id=job.id,
    )
    assert "memory=hybrid" in result.analysis
    assert "Nội dung hook" in _mock_llm["ctx"]


@pytest.mark.asyncio
async def test_M7_hybrid_van_goi_retrieve_facts(db_session, _mock_llm, monkeypatch):
    chu = _user(db_session, "m7@example.com")
    job = _job(db_session, chu)
    fact = Fact(
        type=FactType.INFO,
        content="Cảm biến đo nhiệt",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        needs_review=False,
        created_at=datetime.now(UTC),
    )
    db_session.add(fact)
    db_session.add(
        SummaryItem(
            job_id=job.id,
            order_index=0,
            topic="IOT",
            content="Tóm tắt cảm biến",
            confidence=1.0,
        )
    )
    db_session.commit()

    goi = []
    orig = chat_service.retrieve_facts

    def retrieve(*args, **kwargs):
        goi.append(kwargs.get("job_id"))
        return orig(*args, **kwargs)

    monkeypatch.setattr(chat_service, "retrieve_facts", retrieve)

    result = await handle_rag_chat_with_memory(
        db_session,
        chu.id,
        "tóm tắt file này",
        conversation_id=None,
        job_id=job.id,
    )
    assert goi == [job.id]
    assert "memory=hybrid" in result.analysis
    assert "[F1]" in _mock_llm["facts"] or "Cảm biến" in (_mock_llm["facts"] or "")
