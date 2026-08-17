from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from src.db.enums import MeetingStatus, UserRole
from src.db.models import Meeting, User
from src.services import meeting_speaker_service


def _meeting(db_session, *, started_at: datetime) -> tuple[User, Meeting]:
    user = User(
        email=f"anchor-{uuid.uuid4()}@example.com",
        full_name="Host",
        role=UserRole.USER,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Họp",
        room_name=f"ANCHOR-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.LIVE,
        started_at=started_at,
    )
    db_session.add(meeting)
    db_session.commit()
    return user, meeting


def test_recording_anchor_tinh_hoan_toan_tu_dong_ho_server(db_session, tmp_path, monkeypatch):
    started_at = datetime(2026, 8, 17, 8, 0, tzinfo=UTC)
    user, meeting = _meeting(db_session, started_at=started_at)
    monkeypatch.setattr(meeting_speaker_service, "SPEAKERS_ROOT", tmp_path)

    anchor_ms = meeting_speaker_service.create_recording_anchor(
        db_session,
        user,
        meeting.id,
        now_server=started_at + timedelta(seconds=12, milliseconds=345),
    )

    assert anchor_ms == 12_345
    assert meeting_speaker_service._load_recording_anchor(meeting.id, user.id) == 12_345


def test_anchor_server_bo_qua_offset_ms_lech_tu_client(db_session, tmp_path, monkeypatch):
    started_at = datetime(2026, 8, 17, 8, 0, tzinfo=UTC)
    user, meeting = _meeting(db_session, started_at=started_at)
    monkeypatch.setattr(meeting_speaker_service, "SPEAKERS_ROOT", tmp_path)
    meeting_speaker_service.create_recording_anchor(
        db_session,
        user,
        meeting.id,
        now_server=started_at + timedelta(seconds=7),
    )

    def fake_write_mp3(_raw, dest, filename):
        _ = filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"mp3")

    monkeypatch.setattr(meeting_speaker_service, "_write_mp3", fake_write_mp3)
    monkeypatch.setattr(meeting_speaker_service, "_duration_ms", lambda _path: 2_000)
    captured: dict[str, int] = {}

    def fake_ingest(_db, _user, _meeting_id, _path, *, offset_ms):
        captured["offset_ms"] = offset_ms
        return []

    monkeypatch.setattr(
        meeting_speaker_service.meeting_transcript_service,
        "ingest_speaker_audio_from_path",
        fake_ingest,
    )

    item = meeting_speaker_service.save_speaker_mp3(
        db_session,
        user,
        meeting.id,
        b"audio",
        filename="speaker.webm",
        offset_ms=999_999,
    )

    assert captured["offset_ms"] == 7_000
    assert item.start_ms == 7_000
