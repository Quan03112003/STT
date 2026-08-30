"""Ghi / xoá facts: flush rồi mới citation; xoá citation trước fact."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from src.agents.formatting import Block, Segment, Transcript
from src.db.enums import (
    AudioJobStatus,
    CitationSourceType,
    ClaimType,
    ConversationType,
    FactSourceType,
    FactType,
    MessageSenderRole,
    MessageType,
    UserRole,
)
from src.db.models import (
    AudioJob,
    Citation,
    Conversation,
    ConversationMember,
    Fact,
    Message,
    TranscriptSegment,
    User,
)
from src.services import audio_pipeline_service as aps
from src.services.audio_pipeline_service import (
    PipelinePersistenceTarget,
    _ghi_ket_qua,
    _summarize,
    _xoa_ket_qua_tom_tat,
)


def _user_job(db):
    user = User(email="a@example.com", full_name="A", role=UserRole.USER, is_active=True)
    db.add(user)
    db.flush()
    job = AudioJob(
        user_id=user.id,
        title="họp",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db.add(job)
    db.flush()
    return user, job


def test_ghi_facts_flush_roi_moi_citation(db_session):
    _user, job = _user_job(db_session)
    seg_row = TranscriptSegment(
        job_id=job.id, start_ms=0, end_ms=1000, text_raw="chốt DeepSeek"
    )
    db_session.add(seg_row)
    db_session.flush()

    seg = Segment(id="S0", start_ms=0, end_ms=1000, text_raw="chốt DeepSeek")
    tr = Transcript(
        source_type="audio_job",
        source_id=str(job.id),
        title="họp",
        total_duration_sec=1,
        blocks=[Block(id="B1", header="x", start_ms=0, end_ms=1000, segments=[seg])],
    )
    payload = {
        "facts": [
            {
                "type": "decision",
                "topic": "LLM",
                "content": "Nhóm chốt DeepSeek",
                "owner_name": "",
                "due_date": "2026-09-15",
                "evidence": [{"segment_id": "S0", "quote": "chốt DeepSeek"}],
            }
        ],
        "highlights": [],
    }
    _ghi_ket_qua(
        db_session,
        PipelinePersistenceTarget.audio_job(job.id),
        tr,
        {"S0": seg_row.id},
        payload,
    )
    db_session.flush()

    fact = db_session.scalar(select(Fact))
    assert fact is not None
    assert fact.type == FactType.DECISION
    assert fact.source_type == FactSourceType.AUDIO_JOB.value
    assert fact.source_id == job.id
    assert fact.owner_user_id is None
    assert fact.due_date is not None

    cite = db_session.scalar(select(Citation).where(Citation.claim_type == ClaimType.FACT))
    assert cite is not None
    assert cite.claim_id == fact.id
    assert cite.source_type == CitationSourceType.TRANSCRIPT_SEGMENT
    assert cite.source_id == seg_row.id


def test_xoa_citation_truoc_fact(db_session):
    _user, job = _user_job(db_session)
    fact = Fact(
        type=FactType.INFO,
        content="Ngân sách Modal dưới 50 USD",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        created_at=datetime.now(UTC),
    )
    db_session.add(fact)
    db_session.flush()
    db_session.add(
        Citation(
            claim_type=ClaimType.FACT,
            claim_id=fact.id,
            source_type=CitationSourceType.TRANSCRIPT_SEGMENT,
            source_id=fact.id,
            quote="50 USD",
        )
    )
    db_session.flush()

    _xoa_ket_qua_tom_tat(db_session, job)
    db_session.flush()

    assert db_session.scalar(select(func.count()).select_from(Fact)) == 0
    assert (
        db_session.scalar(
            select(func.count()).select_from(Citation).where(Citation.claim_type == ClaimType.FACT)
        )
        == 0
    )


def test_summarize_giu_facts_khi_analyst_loi(db_session, monkeypatch):
    """Analyst hỏng vẫn commit sự kiện — rollback sau raise không nuốt bản ghi đã commit."""
    _user, job = _user_job(db_session)
    db_session.add(
        TranscriptSegment(job_id=job.id, start_ms=0, end_ms=1000, text_raw="chốt DeepSeek")
    )
    db_session.commit()

    async def fake_pipeline(_tr, on_step=None, **_kwargs):
        return {
            "facts": [
                {
                    "type": "decision",
                    "topic": "LLM",
                    "content": "Nhóm chốt DeepSeek",
                    "owner_name": "",
                    "due_date": "",
                    "evidence": [{"segment_id": "S0", "quote": "chốt DeepSeek"}],
                }
            ],
            "pipeline_error": "Analyst: boom",
            "highlights": [],
            "summary": None,
            "critique": [],
        }

    monkeypatch.setattr(aps, "run_meeting_pipeline", fake_pipeline)

    with pytest.raises(RuntimeError, match="Pipeline dừng giữa chừng"):
        _summarize(db_session, job)

    db_session.rollback()
    fact = db_session.scalar(select(Fact))
    assert fact is not None
    assert fact.content == "Nhóm chốt DeepSeek"


def test_voice_chat_transcript_va_fact_gan_dung_conversation(db_session):
    user, job = _user_job(db_session)
    conversation = Conversation(type=ConversationType.DIRECT, created_by=user.id)
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        ConversationMember(
            conversation_id=conversation.id,
            user_id=user.id,
            joined_at=datetime.now(UTC),
        )
    )
    message = Message(
        conversation_id=conversation.id,
        sender_id=user.id,
        sender_role=MessageSenderRole.USER,
        type=MessageType.VOICE,
        audio_job_id=job.id,
        audio_object_key=job.source_object_key,
        audio_duration_sec=1,
    )
    db_session.add(message)
    db_session.flush()

    segment = Segment(
        id="S0",
        start_ms=0,
        end_ms=1000,
        text_raw="nhóm chốt DeepSeek",
        speaker_label="SPEAKER_00",
    )
    transcript = Transcript(
        source_type="audio_job",
        source_id=str(job.id),
        title="voice chat",
        total_duration_sec=1,
        blocks=[Block(id="B1", header="x", start_ms=0, end_ms=1000, segments=[segment])],
    )
    aps._ghi_transcript(db_session, job, transcript)
    db_session.flush()
    assert message.content == "SPEAKER_00: nhóm chốt DeepSeek"

    rows = aps._ghi_facts(
        db_session,
        PipelinePersistenceTarget.audio_job(job.id),
        [{"type": "decision", "content": "Nhóm chốt DeepSeek"}],
    )
    db_session.flush()
    assert rows[0][1].conversation_id == conversation.id
