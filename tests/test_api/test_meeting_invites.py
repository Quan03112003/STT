"""Regression tests cho lời mời họp trong chuông thông báo."""

import uuid

import pytest

from src.db.models import MeetingParticipant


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


async def _create_and_invite(api) -> tuple[str, uuid.UUID, str, uuid.UUID]:
    host_token, _ = await _register(api, "invite-host@example.com", "Nguyễn Chủ Phòng")
    created = await api.post(
        "/api/v1/meetings",
        headers={"Authorization": f"Bearer {host_token}"},
        json={"title": "Họp kế hoạch quý", "password": None},
    )
    assert created.status_code == 201, created.json()

    guest_token, guest_id = await _register(api, "invite-guest@example.com", "Trần Khách Mời")
    sent = await api.post(
        f"/api/v1/meetings/{created.json()['id']}/invite",
        headers={"Authorization": f"Bearer {host_token}"},
        json={"email": "invite-guest@example.com"},
    )
    assert sent.status_code == 204, sent.text
    return guest_token, guest_id, created.json()["room_name"], uuid.UUID(created.json()["id"])


@pytest.mark.asyncio
async def test_invite_shows_inviter_and_meeting_then_can_be_declined(api, db_session):
    guest_token, guest_id, room_name, meeting_id = await _create_and_invite(api)

    listed = await api.get(
        "/api/v1/meetings/invites",
        headers={"Authorization": f"Bearer {guest_token}"},
    )
    assert listed.status_code == 200
    assert listed.json() == [
        {
            "id": listed.json()[0]["id"],
            "meeting_id": str(meeting_id),
            "meeting_title": "Họp kế hoạch quý",
            "room_name": room_name,
            "invited_by_name": "Nguyễn Chủ Phòng",
            "created_at": listed.json()[0]["created_at"],
        }
    ]

    declined = await api.post(
        f"/api/v1/meetings/invites/{listed.json()[0]['id']}/decline",
        headers={"Authorization": f"Bearer {guest_token}"},
    )
    assert declined.status_code == 204

    after = await api.get(
        "/api/v1/meetings/invites",
        headers={"Authorization": f"Bearer {guest_token}"},
    )
    assert after.json() == []
    assert db_session.query(MeetingParticipant).filter_by(user_id=guest_id).one_or_none() is None


@pytest.mark.asyncio
async def test_accept_invite_adds_participant_and_removes_notification(api, db_session):
    guest_token, guest_id, room_name, _ = await _create_and_invite(api)
    listed = await api.get(
        "/api/v1/meetings/invites",
        headers={"Authorization": f"Bearer {guest_token}"},
    )
    invite_id = listed.json()[0]["id"]

    accepted = await api.post(
        f"/api/v1/meetings/invites/{invite_id}/accept",
        headers={"Authorization": f"Bearer {guest_token}"},
    )

    assert accepted.status_code == 200, accepted.json()
    assert accepted.json()["room_name"] == room_name
    assert db_session.query(MeetingParticipant).filter_by(user_id=guest_id).one() is not None
    remaining = await api.get(
        "/api/v1/meetings/invites",
        headers={"Authorization": f"Bearer {guest_token}"},
    )
    assert remaining.json() == []


@pytest.mark.asyncio
async def test_sending_the_same_invite_twice_is_idempotent_success(api):
    guest_token, _, _, meeting_id = await _create_and_invite(api)
    host_login = await api.post(
        "/api/v1/auth/login",
        json={"email": "invite-host@example.com", "password": "matkhau-rat-manh"},
    )
    assert host_login.status_code == 200

    sent_again = await api.post(
        f"/api/v1/meetings/{meeting_id}/invite",
        headers={"Authorization": f"Bearer {host_login.json()['access_token']}"},
        json={"email": "invite-guest@example.com"},
    )
    assert sent_again.status_code == 204, sent_again.text

    listed = await api.get(
        "/api/v1/meetings/invites",
        headers={"Authorization": f"Bearer {guest_token}"},
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 1
