"""Mẫu test cho tầng service.

Quy ước: `tests/` soi gương `src/` — `src/services/chat_service.py`
→ `tests/test_services/test_chat_service.py`. Tên hàm test: `test_<việc>_<tình huống>`.
"""

import uuid
from datetime import UTC, datetime

import pytest

from src.core.exceptions import ExternalServiceError, ForbiddenError, NotFoundError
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
from src.services import chat_service


class _FakeAgent:
    """Agent giả để test không cần gọi OpenAI (tốn tiền + chậm + không ổn định)."""

    def __init__(self, result: dict | None = None, error: Exception | None = None) -> None:
        self._result = result or {}
        self._error = error

    async def ainvoke(self, state: dict) -> dict:
        if self._error:
            raise self._error
        return self._result


@pytest.mark.asyncio
async def test_handle_chat_returns_agent_result(monkeypatch):
    fake = _FakeAgent({"response": "Xin chào", "analysis": "greeting"})
    monkeypatch.setattr(chat_service, "agent", fake)

    result = await chat_service.handle_chat("hello")

    assert result.response == "Xin chào"
    assert result.analysis == "greeting"


@pytest.mark.asyncio
async def test_handle_chat_wraps_agent_error(monkeypatch):
    fake = _FakeAgent(error=RuntimeError("LLM timeout"))
    monkeypatch.setattr(chat_service, "agent", fake)

    with pytest.raises(ExternalServiceError):
        await chat_service.handle_chat("hello")


@pytest.mark.asyncio
async def test_handle_chat_rag_khong_co_fact(db_session, monkeypatch):
    user = User(email="rag@example.com", full_name="Rag", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.commit()

    async def rw(msg: str, history: str = "") -> str:
        return msg

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "retrieve_facts", lambda *_a, **_k: [])

    result = await chat_service.handle_chat("tuần trước chốt gì?", db=db_session, user_id=user.id)

    assert "Chưa có sự kiện" in result.response
    assert result.citations == []


@pytest.mark.asyncio
async def test_handle_chat_theo_file_khong_tron_file_khac(db_session, monkeypatch):
    from src.db.enums import AudioJobStatus
    from src.db.models import AudioJob

    user = User(email="filechat@example.com", full_name="FC", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.flush()
    job = AudioJob(
        user_id=user.id,
        title="hop",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.commit()

    async def rw(msg: str, history: str = "") -> str:
        return msg

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "retrieve_facts", lambda *_a, **_k: [])

    result = await chat_service.handle_chat(
        "file này chốt gì?",
        db=db_session,
        user_id=user.id,
        job_id=job.id,
    )
    assert "file này" in result.response


@pytest.mark.asyncio
async def test_handle_chat_job_cua_nguoi_khac(db_session):
    from src.db.enums import AudioJobStatus
    from src.db.models import AudioJob

    alice = User(email="own@example.com", full_name="Own", role=UserRole.USER, is_active=True)
    eve = User(email="evejob@example.com", full_name="Eve", role=UserRole.USER, is_active=True)
    db_session.add_all([alice, eve])
    db_session.flush()
    job = AudioJob(
        user_id=alice.id,
        title="hop alice",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.commit()

    with pytest.raises(NotFoundError):
        await chat_service.handle_chat(
            "file này chốt gì?",
            db=db_session,
            user_id=eve.id,
            job_id=job.id,
        )


@pytest.mark.asyncio
async def test_handle_chat_rag_tra_loi_tu_fact(db_session, monkeypatch):
    user = User(email="rag2@example.com", full_name="Rag2", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.commit()

    hit_id = uuid.uuid4()

    async def rw(msg: str, history: str = "") -> str:
        return "chốt DeepSeek"

    class _Hit:
        def __init__(self) -> None:
            self.id = hit_id
            self.type = "decision"
            self.content = "Nhóm chốt DeepSeek"
            self.source_type = "audio_job"
            self.source_id = uuid.uuid4()

    async def tra_loi(query: str, facts_text: str, **_kw) -> str:
        assert "DeepSeek" in query
        assert "[F1]" in facts_text
        return "Nhóm đã chốt DeepSeek [F1]."

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "retrieve_facts", lambda *_a, **_k: [_Hit()])
    monkeypatch.setattr(chat_service, "generate_rag_answer", tra_loi)

    result = await chat_service.handle_chat("cái đó thì sao?", db=db_session, user_id=user.id)

    assert result.response == "Nhóm đã chốt DeepSeek [F1]."
    assert len(result.citations) == 1
    assert result.citations[0].id == hit_id


@pytest.mark.asyncio
async def test_handle_chat_job_id_khong_thuoc_ve_user_tra_404(db_session, monkeypatch):
    owner = User(email="owner@example.com", full_name="Owner", role=UserRole.USER, is_active=True)
    khac = User(email="khac@example.com", full_name="Khác", role=UserRole.USER, is_active=True)
    db_session.add_all([owner, khac])
    db_session.commit()

    job = AudioJob(user_id=owner.id, title="J", status=AudioJobStatus.DONE, source_object_key="audio/x.mp3")
    db_session.add(job)
    db_session.commit()

    async def khong_duoc_goi(*_a, **_k):
        raise AssertionError("retrieve_facts không được gọi khi chưa qua kiểm quyền job")

    monkeypatch.setattr(chat_service, "retrieve_facts", khong_duoc_goi)

    with pytest.raises(NotFoundError):
        await chat_service.handle_chat("file này chốt gì?", db=db_session, user_id=khac.id, job_id=job.id)


@pytest.mark.asyncio
async def test_handle_chat_job_id_chi_dung_fact_cua_file_do(db_session, monkeypatch):
    owner = User(email="owner2@example.com", full_name="Owner", role=UserRole.USER, is_active=True)
    db_session.add(owner)
    db_session.commit()

    job = AudioJob(user_id=owner.id, title="J", status=AudioJobStatus.DONE, source_object_key="audio/x.mp3")
    db_session.add(job)
    db_session.commit()

    goi_voi_job_id: list = []

    async def rw(msg: str, history: str = "") -> str:
        assert history == "", "chat theo file không bơm lịch sử hội thoại"
        return msg

    def gia_lap_retrieve(db, user_id, query, *, conversation_id=None, job_id=None, limit=8):
        goi_voi_job_id.append(job_id)
        return []

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "retrieve_facts", gia_lap_retrieve)

    result = await chat_service.handle_chat("file này chốt gì?", db=db_session, user_id=owner.id, job_id=job.id)

    assert goi_voi_job_id == [job.id]
    assert "Chưa có sự kiện" in result.response


@pytest.mark.asyncio
async def test_handle_chat_tra_ve_audio_job_id_va_citation_de_nghe_lai(db_session, monkeypatch):
    """FE cần audio_job_id + start_ms/end_ms để phát đúng đoạn gốc dưới mỗi [F] — kiểm bằng
    dữ liệu thật (Fact + TranscriptSegment + Citation), không mock `retrieve_facts`."""
    user = User(email="playback@example.com", full_name="PB", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.commit()

    job = AudioJob(user_id=user.id, title="J", status=AudioJobStatus.DONE, source_object_key="audio/x.mp3")
    db_session.add(job)
    db_session.flush()

    seg = TranscriptSegment(job_id=job.id, start_ms=1000, end_ms=5000, text_raw="chốt dùng DeepSeek nhé mọi người")
    db_session.add(seg)
    db_session.flush()

    fact = Fact(
        type=FactType.DECISION,
        content="Nhóm chốt dùng DeepSeek",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        confidence=1.0,
    )
    db_session.add(fact)
    db_session.flush()

    db_session.add(
        Citation(
            claim_type=ClaimType.FACT,
            claim_id=fact.id,
            source_type=CitationSourceType.TRANSCRIPT_SEGMENT,
            source_id=seg.id,
            quote="Chốt dùng DeepSeek.",
            start_ms=1200,
            end_ms=4800,
        )
    )
    db_session.commit()

    async def rw(msg: str, history: str = "") -> str:
        return "DeepSeek"

    async def tra_loi(query: str, facts_text: str, **_kw) -> str:
        return "Đã chốt [F1]."

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "generate_rag_answer", tra_loi)

    result = await chat_service.handle_chat("chốt gì vậy?", db=db_session, user_id=user.id, job_id=job.id)

    assert len(result.citations) == 1
    hit = result.citations[0]
    assert hit.audio_job_id == job.id
    assert len(hit.citations) == 1
    assert hit.citations[0].quote == "Chốt dùng DeepSeek."
    assert hit.citations[0].text_raw == "chốt dùng DeepSeek nhé mọi người"
    assert hit.citations[0].start_ms == 1200
    assert hit.citations[0].end_ms == 4800


def test_get_or_create_direct_conversation_reuses_existing_one(db_session):
    user_a = User(email="a@example.com", full_name="User A", role=UserRole.USER, is_active=True)
    user_b = User(email="b@example.com", full_name="User B", role=UserRole.USER, is_active=True)
    db_session.add_all([user_a, user_b])
    db_session.commit()

    existing_conversation = Conversation(type=ConversationType.DIRECT, created_by=user_a.id)
    db_session.add(existing_conversation)
    db_session.flush()
    db_session.add_all(
        [
            ConversationMember(
                conversation_id=existing_conversation.id, user_id=user_a.id, joined_at=datetime.now(UTC)
            ),
            ConversationMember(
                conversation_id=existing_conversation.id, user_id=user_b.id, joined_at=datetime.now(UTC)
            ),
        ]
    )
    db_session.commit()

    result = chat_service.get_or_create_direct_conversation(db_session, user_a.id, user_b.id)

    assert result.id == existing_conversation.id
    assert result.partner is not None
    assert result.partner.id == user_b.id


def test_list_conversations_for_user_falls_back_to_message_history(db_session):
    user = User(email="chat@example.com", full_name="Chat User", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.commit()

    conversation = Conversation(type=ConversationType.DIRECT, created_by=user.id)
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            sender_id=user.id,
            sender_role=MessageSenderRole.USER,
            type=MessageType.TEXT,
            content="hello",
        )
    )
    db_session.commit()

    results = chat_service.list_conversations_for_user(db_session, user.id)

    assert len(results) == 1
    assert results[0].id == conversation.id
    assert results[0].last_message == "hello"


def test_group_creator_can_add_and_remove_member(db_session):
    creator = User(email="creator@example.com", full_name="Creator", role=UserRole.USER, is_active=True)
    member = User(email="member@example.com", full_name="Member", role=UserRole.USER, is_active=True)
    added = User(email="added@example.com", full_name="Added", role=UserRole.USER, is_active=True)
    db_session.add_all([creator, member, added])
    db_session.commit()
    group = Conversation(type=ConversationType.GROUP, created_by=creator.id)
    db_session.add(group)
    db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all(
        [
            ConversationMember(conversation_id=group.id, user_id=creator.id, joined_at=now),
            ConversationMember(conversation_id=group.id, user_id=member.id, joined_at=now),
        ]
    )
    db_session.commit()
    result = chat_service.add_group_member(db_session, creator.id, group.id, added.id)
    assert {item.id for item in result.members} == {creator.id, member.id, added.id}
    chat_service.remove_group_member(db_session, creator.id, group.id, added.id)
    assert {item.id for item in chat_service.get_group_members(db_session, creator.id, group.id).members} == {
        creator.id,
        member.id,
    }


def test_non_creator_cannot_manage_group_members(db_session):
    creator = User(email="creator2@example.com", full_name="Creator", role=UserRole.USER, is_active=True)
    member = User(email="member2@example.com", full_name="Member", role=UserRole.USER, is_active=True)
    db_session.add_all([creator, member])
    db_session.commit()
    group = Conversation(type=ConversationType.GROUP, created_by=creator.id)
    db_session.add(group)
    db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all(
        [
            ConversationMember(conversation_id=group.id, user_id=creator.id, joined_at=now),
            ConversationMember(conversation_id=group.id, user_id=member.id, joined_at=now),
        ]
    )
    db_session.commit()
    with pytest.raises(ForbiddenError):
        chat_service.remove_group_member(db_session, member.id, group.id, creator.id)


def test_voice_message_tao_audio_job_va_enqueue_phowhisper(db_session, monkeypatch):
    from src.db.models import AudioJob

    user = User(email="voicechat@example.com", full_name="Voice Chat", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.flush()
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
    db_session.commit()

    class _Storage:
        def upload_file(self, **_kwargs):
            return None

        def create_download_url(self, object_key: str):
            return f"https://example.test/{object_key}"

    queued: list[uuid.UUID] = []
    monkeypatch.setattr(chat_service, "get_storage_service", lambda: _Storage())
    monkeypatch.setattr(
        chat_service,
        "_enqueue_voice_audio_job",
        lambda _db, job: queued.append(job.id),
    )

    result = chat_service.create_voice_message(
        db_session,
        user.id,
        conversation.id,
        audio_data=b"voice-data",
        content_type="audio/webm",
        duration_sec=12,
    )

    message = db_session.get(Message, result.id)
    job = db_session.get(AudioJob, result.audio_job_id)
    assert message is not None and job is not None
    assert message.audio_job_id == job.id
    assert message.audio_object_key == job.source_object_key
    assert job.duration_sec == 12
    assert queued == [job.id]


def test_recipient_can_read_voice_insight_but_outsider_and_standalone_job_cannot(db_session):
    owner = User(email="voice-owner@example.com", full_name="Chủ voice", role=UserRole.USER, is_active=True)
    recipient = User(email="voice-recipient@example.com", full_name="Người nhận", role=UserRole.USER, is_active=True)
    outsider = User(email="voice-outsider@example.com", full_name="Người ngoài", role=UserRole.USER, is_active=True)
    db_session.add_all([owner, recipient, outsider])
    db_session.flush()
    conversation = Conversation(type=ConversationType.DIRECT, created_by=owner.id)
    db_session.add(conversation)
    db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all(
        [
            ConversationMember(conversation_id=conversation.id, user_id=owner.id, joined_at=now),
            ConversationMember(conversation_id=conversation.id, user_id=recipient.id, joined_at=now),
        ]
    )
    linked_job = AudioJob(
        user_id=owner.id,
        title="Voice trong chat",
        source_object_key="voice/linked.webm",
        status=AudioJobStatus.DONE,
        summary_text="Đã chốt lịch demo.",
    )
    standalone_job = AudioJob(
        user_id=owner.id,
        title="Voice độc lập",
        source_object_key="voice/standalone.mp3",
        status=AudioJobStatus.DONE,
    )
    db_session.add_all([linked_job, standalone_job])
    db_session.flush()
    message = Message(
        conversation_id=conversation.id,
        sender_id=owner.id,
        sender_role=MessageSenderRole.USER,
        type=MessageType.VOICE,
        content="Thứ sáu chúng ta demo.",
        audio_job_id=linked_job.id,
    )
    db_session.add(message)
    db_session.commit()

    insight = chat_service.get_voice_message_insight(db_session, recipient.id, message.id)
    assert insight.summary == "Đã chốt lịch demo."
    assert insight.transcript == "Thứ sáu chúng ta demo."
    assert insight.can_ask is True

    with pytest.raises(NotFoundError):
        chat_service.get_voice_message_insight(db_session, outsider.id, message.id)
    with pytest.raises(NotFoundError):
        chat_service.lay_audio_job_trong_hoi_thoai(
            db_session,
            recipient.id,
            standalone_job.id,
        )


def test_request_voice_insight_idempotent_and_force_enqueues_once(db_session, monkeypatch):
    user = User(email="voice-force@example.com", full_name="Voice Force", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.flush()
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
    job = AudioJob(
        user_id=user.id,
        title="Voice đã tóm tắt",
        source_object_key="voice/force.webm",
        status=AudioJobStatus.DONE,
        summary_text="Kết quả cũ",
    )
    db_session.add(job)
    db_session.flush()
    message = Message(
        conversation_id=conversation.id,
        sender_id=user.id,
        sender_role=MessageSenderRole.USER,
        type=MessageType.VOICE,
        content="Nội dung voice ngắn",
        audio_job_id=job.id,
    )
    db_session.add(message)
    db_session.commit()

    queued: list[uuid.UUID] = []
    monkeypatch.setattr(
        chat_service,
        "_enqueue_voice_insight_job",
        lambda _db, queued_job, _worker: queued.append(queued_job.id),
    )

    chat_service.request_voice_message_insight(db_session, user.id, message.id)
    assert queued == []

    chat_service.request_voice_message_insight(
        db_session,
        user.id,
        message.id,
        force=True,
    )
    assert queued == [job.id]


def test_voice_job_context_uses_transcript_and_summary_and_is_bounded(db_session):
    user = User(email="voice-context@example.com", full_name="Voice Context", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.flush()
    conversation = Conversation(type=ConversationType.DIRECT, created_by=user.id)
    db_session.add(conversation)
    db_session.flush()
    job = AudioJob(
        user_id=user.id,
        title="Voice ngắn",
        source_object_key="voice/context.webm",
        status=AudioJobStatus.DONE,
        summary_text="Tóm tắt ngắn",
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            sender_id=user.id,
            sender_role=MessageSenderRole.USER,
            type=MessageType.VOICE,
            content="Bản ghi có thể dùng để hỏi đáp dù không có fact.",
            audio_job_id=job.id,
        )
    )
    db_session.commit()

    context = chat_service._noi_dung_voice_theo_job(db_session, job.id, max_chars=50)

    assert context.startswith("Tóm tắt voice: Tóm tắt ngắn")
    assert context.endswith("…")
    assert len(context) <= 51


@pytest.mark.asyncio
async def test_memory_chat_recipient_can_ask_short_voice_without_facts(
    db_session,
    monkeypatch,
):
    from src.services import memory_chat_service

    sender = User(email="memory-sender@example.com", full_name="Người gửi", role=UserRole.USER, is_active=True)
    recipient = User(email="memory-recipient@example.com", full_name="Người nhận", role=UserRole.USER, is_active=True)
    db_session.add_all([sender, recipient])
    db_session.flush()
    conversation = Conversation(type=ConversationType.DIRECT, created_by=sender.id)
    db_session.add(conversation)
    db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all(
        [
            ConversationMember(conversation_id=conversation.id, user_id=sender.id, joined_at=now),
            ConversationMember(
                conversation_id=conversation.id,
                user_id=recipient.id,
                joined_at=now,
            ),
        ]
    )
    job = AudioJob(
        user_id=sender.id,
        title="Voice bốn giây",
        source_object_key="voice/short.webm",
        status=AudioJobStatus.DONE,
        summary_text=None,
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            sender_id=sender.id,
            sender_role=MessageSenderRole.USER,
            type=MessageType.VOICE,
            content="Nhớ gửi báo cáo lúc năm giờ.",
            audio_job_id=job.id,
        )
    )
    db_session.commit()

    async def rewrite(message: str, _history: str = "") -> str:
        return message

    async def answer(_query: str, facts_text: str, **kwargs) -> str:
        assert facts_text == ""
        assert "Nhớ gửi báo cáo lúc năm giờ." in kwargs["conversation_context"]
        assert kwargs["chi_mot_file"] is True
        return "Voice nhắc gửi báo cáo lúc năm giờ."

    monkeypatch.setattr(chat_service, "rewrite_query", rewrite)
    monkeypatch.setattr(chat_service, "retrieve_facts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(chat_service, "generate_rag_answer", answer)
    monkeypatch.setattr(memory_chat_service, "phan_loai_ngu_canh", lambda *_args, **_kwargs: "semantic")
    monkeypatch.setattr(memory_chat_service, "lay_ho_so", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(memory_chat_service, "ghep_khoi_ho_so", lambda _profile: "")

    result = await memory_chat_service.handle_rag_chat_with_memory(
        db_session,
        recipient.id,
        "Voice nhắc gì?",
        conversation_id=None,
        job_id=job.id,
    )

    assert result.response == "Voice nhắc gửi báo cáo lúc năm giờ."


@pytest.mark.asyncio
async def test_chat_chi_dung_noi_dung_conversation_dang_mo(db_session, monkeypatch):
    user = User(email="scope@example.com", full_name="Scope", role=UserRole.USER, is_active=True)
    db_session.add(user)
    db_session.flush()
    conv_a = Conversation(type=ConversationType.DIRECT, created_by=user.id)
    conv_b = Conversation(type=ConversationType.DIRECT, created_by=user.id)
    db_session.add_all([conv_a, conv_b])
    db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all(
        [
            ConversationMember(conversation_id=conv_a.id, user_id=user.id, joined_at=now),
            ConversationMember(conversation_id=conv_b.id, user_id=user.id, joined_at=now),
            Message(
                conversation_id=conv_a.id,
                sender_id=user.id,
                sender_role=MessageSenderRole.USER,
                type=MessageType.TEXT,
                content="bí mật ngoài phạm vi",
            ),
            Message(
                conversation_id=conv_b.id,
                sender_id=user.id,
                sender_role=MessageSenderRole.USER,
                type=MessageType.TEXT,
                content="nội dung đúng phạm vi",
            ),
        ]
    )
    db_session.commit()

    async def rw(message: str, _history: str = "") -> str:
        return message

    async def answer(_query: str, _facts: str, **kwargs) -> str:
        context = kwargs["conversation_context"]
        assert "nội dung đúng phạm vi" in context
        assert "bí mật ngoài phạm vi" not in context
        assert kwargs["chi_mot_hoi_thoai"] is True
        return "Câu trả lời trong phạm vi [M1]."

    monkeypatch.setattr(chat_service, "rewrite_query", rw)
    monkeypatch.setattr(chat_service, "retrieve_facts", lambda *_a, **_k: [])
    monkeypatch.setattr(chat_service, "generate_rag_answer", answer)

    result = await chat_service.handle_chat(
        "đã nói gì?",
        db=db_session,
        user_id=user.id,
        conversation_id=conv_b.id,
    )

    assert result.response == "Câu trả lời trong phạm vi [M1]."
