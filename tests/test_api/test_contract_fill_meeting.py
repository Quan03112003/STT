"""POST /contracts/fill chấp nhận nguồn meeting đã có facts."""

import uuid

import pytest

from src.db.enums import ContractTemplateStatus, FactSourceType, FactType, MeetingStatus
from src.db.models import ContractTemplate, Fact, Meeting
from src.services import contract_fill_service as cfs


class _Queue:
    def enqueue(self, *args, **kwargs):
        return type("Job", (), {"id": "rq-meeting-fill"})()


@pytest.mark.asyncio
async def test_post_contract_fill_meeting_tra_201(api, db_session, monkeypatch):
    register = await api.post(
        "/api/v1/auth/register",
        json={
            "email": "meeting-fill-api@example.com",
            "password": "matkhau-rat-manh",
            "full_name": "Nguyễn Văn Host",
        },
    )
    body = register.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    user_id = uuid.UUID(body["user"]["id"])

    template = ContractTemplate(
        user_id=user_id,
        title="Mẫu biên bản",
        original_filename="minutes.docx",
        storage_object_key=f"templates/{user_id}/minutes/source.docx",
        status=ContractTemplateStatus.PARSED,
    )
    meeting = Meeting(
        host_id=user_id,
        title="Họp API",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db_session.add_all([template, meeting])
    db_session.flush()
    db_session.add(
        Fact(
            type=FactType.INFO,
            content="Cuộc họp đã có dữ liệu",
            source_type=FactSourceType.MEETING.value,
            source_id=meeting.id,
            needs_review=False,
        )
    )
    db_session.commit()
    monkeypatch.setattr(cfs, "get_queue", lambda: _Queue())

    response = await api.post(
        "/api/v1/contracts/fill",
        headers=headers,
        json={
            "template_id": str(template.id),
            "source_type": "meeting",
            "source_id": str(meeting.id),
        },
    )

    assert response.status_code == 201
    assert response.json()["source_type"] == FactSourceType.MEETING.value
