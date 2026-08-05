"""Mẫu test cho tầng service.

Quy ước: `tests/` soi gương `src/` — `src/services/chat_service.py`
→ `tests/test_services/test_chat_service.py`. Tên hàm test: `test_<việc>_<tình huống>`.
"""

from datetime import UTC, datetime

import pytest

from src.core.exceptions import ExternalServiceError, ForbiddenError
from src.db.enums import ConversationType, MessageSenderRole, MessageType, UserRole
from src.db.models import Conversation, ConversationMember, Message, User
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


def test_get_or_create_direct_conversation_reuses_existing_one(db_session):
    user_a = User(email="a@example.com", full_name="User A", role=UserRole.USER, is_active=True)
    user_b = User(email="b@example.com", full_name="User B", role=UserRole.USER, is_active=True)
    db_session.add_all([user_a, user_b])
    db_session.commit()

    existing_conversation = Conversation(type=ConversationType.DIRECT, created_by=user_a.id)
    db_session.add(existing_conversation)
    db_session.flush()
    db_session.add_all([
        ConversationMember(conversation_id=existing_conversation.id, user_id=user_a.id, joined_at=datetime.now(UTC)),
        ConversationMember(conversation_id=existing_conversation.id, user_id=user_b.id, joined_at=datetime.now(UTC)),
    ])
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
    db_session.add_all([creator, member, added]); db_session.commit()
    group = Conversation(type=ConversationType.GROUP, created_by=creator.id)
    db_session.add(group); db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all([ConversationMember(conversation_id=group.id, user_id=creator.id, joined_at=now), ConversationMember(conversation_id=group.id, user_id=member.id, joined_at=now)])
    db_session.commit()
    result = chat_service.add_group_member(db_session, creator.id, group.id, added.id)
    assert {item.id for item in result.members} == {creator.id, member.id, added.id}
    chat_service.remove_group_member(db_session, creator.id, group.id, added.id)
    assert {item.id for item in chat_service.get_group_members(db_session, creator.id, group.id).members} == {creator.id, member.id}


def test_non_creator_cannot_manage_group_members(db_session):
    creator = User(email="creator2@example.com", full_name="Creator", role=UserRole.USER, is_active=True)
    member = User(email="member2@example.com", full_name="Member", role=UserRole.USER, is_active=True)
    db_session.add_all([creator, member]); db_session.commit()
    group = Conversation(type=ConversationType.GROUP, created_by=creator.id)
    db_session.add(group); db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all([ConversationMember(conversation_id=group.id, user_id=creator.id, joined_at=now), ConversationMember(conversation_id=group.id, user_id=member.id, joined_at=now)])
    db_session.commit()
    with pytest.raises(ForbiddenError):
        chat_service.remove_group_member(db_session, member.id, group.id, creator.id)
