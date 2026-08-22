"""API voice-insight: recipient được dùng chung kết quả, người ngoài vẫn nhận 404."""

import uuid
from datetime import UTC, datetime

import pytest

from src.db.enums import (
    AudioJobStatus,
    ConversationType,
    MessageSenderRole,
    MessageType,
)
from src.db.models import AudioJob, Conversation, ConversationMember, Message
from src.services import chat_service


async def _register(api, email: str) -> tuple[dict[str, str], str]:
    response = await api.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "matkhau-rat-manh",
            "full_name": email.split("@", 1)[0],
        },
    )
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


@pytest.mark.asyncio
async def test_recipient_get_post_voice_insight_and_outsider_gets_404(
    api,
    db_session,
    monkeypatch,
):
    _owner_headers, owner_id = await _register(api, "api-voice-owner@example.com")
    recipient_headers, recipient_id = await _register(api, "api-voice-recipient@example.com")
    outsider_headers, _outsider_id = await _register(api, "api-voice-outsider@example.com")

    owner_uuid = uuid.UUID(owner_id)
    recipient_uuid = uuid.UUID(recipient_id)
    conversation = Conversation(type=ConversationType.DIRECT, created_by=owner_uuid)
    db_session.add(conversation)
    db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all(
        [
            ConversationMember(
                conversation_id=conversation.id,
                user_id=owner_uuid,
                joined_at=now,
            ),
            ConversationMember(
                conversation_id=conversation.id,
                user_id=recipient_uuid,
                joined_at=now,
            ),
        ]
    )
    job = AudioJob(
        user_id=owner_uuid,
        title="Voice API",
        source_object_key="voice/api.webm",
        status=AudioJobStatus.DONE,
        summary_text="Tóm tắt đã có",
    )
    db_session.add(job)
    db_session.flush()
    message = Message(
        conversation_id=conversation.id,
        sender_id=owner_uuid,
        sender_role=MessageSenderRole.USER,
        type=MessageType.VOICE,
        content="Transcript đã có",
        audio_job_id=job.id,
    )
    db_session.add(message)
    db_session.commit()

    monkeypatch.setattr(
        chat_service,
        "_enqueue_voice_insight_job",
        lambda *_args, **_kwargs: pytest.fail("Không được enqueue khi summary đã tồn tại"),
    )

    get_response = await api.get(
        f"/api/v1/chat/messages/{message.id}/voice-insight",
        headers=recipient_headers,
    )
    assert get_response.status_code == 200
    assert get_response.json()["audio_job_id"] == str(job.id)

    post_response = await api.post(
        f"/api/v1/chat/messages/{message.id}/voice-insight",
        json={"force": False},
        headers=recipient_headers,
    )
    assert post_response.status_code == 202
    assert post_response.json()["summary"] == "Tóm tắt đã có"

    outsider_get = await api.get(
        f"/api/v1/chat/messages/{message.id}/voice-insight",
        headers=outsider_headers,
    )
    outsider_post = await api.post(
        f"/api/v1/chat/messages/{message.id}/voice-insight",
        json={"force": False},
        headers=outsider_headers,
    )
    assert outsider_get.status_code == 404
    assert outsider_post.status_code == 404
