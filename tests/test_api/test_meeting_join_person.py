"""Regression test: tài khoản mới phải tham gia được phòng dù chưa có Person."""

import uuid

import pytest

from src.db.models import MeetingParticipant, Person, User


async def _register(api, email: str, full_name: str) -> tuple[str, uuid.UUID]:
    response = await api.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "matkhau-rat-manh",
            "full_name": full_name,
        },
    )
    assert response.status_code == 201
    body = response.json()
    return body["access_token"], uuid.UUID(body["user"]["id"])


@pytest.mark.asyncio
async def test_new_account_without_person_can_join_meeting(api, db_session):
    host_token, host_id = await _register(api, "host-person@example.com", "Chủ phòng")
    host = db_session.get(User, host_id)
    assert host is not None
    db_session.add(Person(full_name=host.full_name, user_id=host.id))
    db_session.commit()

    created = await api.post(
        "/api/v1/meetings",
        headers={"Authorization": f"Bearer {host_token}"},
        json={"title": "Họp kiểm tra", "password": "123456"},
    )
    assert created.status_code == 201, created.json()
    room_name = created.json()["room_name"]

    guest_token, guest_id = await _register(api, "guest-person@example.com", "Khách mới")
    assert db_session.query(Person).filter_by(user_id=guest_id).one_or_none() is None

    joined = await api.post(
        "/api/v1/meetings/join",
        headers={"Authorization": f"Bearer {guest_token}"},
        json={"room_name": room_name, "password": "123456"},
    )

    assert joined.status_code == 200, joined.json()
    person = db_session.query(Person).filter_by(user_id=guest_id).one()
    assert person.full_name == "Khách mới"
    participant = db_session.query(MeetingParticipant).filter_by(user_id=guest_id).one()
    assert participant.person_id == person.id
