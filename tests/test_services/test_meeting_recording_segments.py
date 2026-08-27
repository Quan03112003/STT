from __future__ import annotations

import subprocess
import uuid
from datetime import UTC, datetime

from src.db.enums import MeetingStatus
from src.db.models import Meeting, User
from src.security import recording_store
from src.services import meeting_stream_service


def _meeting(db_session) -> Meeting:
    user = User(email=f"recording-{uuid.uuid4()}@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Recording test",
        room_name=f"PHONG-{uuid.uuid4().hex}",
        status=MeetingStatus.ENDED,
        started_at=datetime.now(UTC),
    )
    db_session.add(meeting)
    db_session.commit()
    return meeting


def test_finalize_reconstructs_continuous_webm_bytes(db_session, monkeypatch, tmp_path):
    meeting = _meeting(db_session)
    monkeypatch.setattr(meeting_stream_service, "RECORDING_SEGMENTS_DIR", str(tmp_path))
    monkeypatch.setattr(recording_store, "upload_bytes", lambda *args, **kwargs: None)

    first = b"webm-header-and-audio"
    second = b"continuation-without-header"
    meeting_stream_service.save_recording_segment(meeting.id, 0, first)
    meeting_stream_service.save_recording_segment(meeting.id, 1, second)

    monkeypatch.setattr("imageio_ffmpeg.get_ffmpeg_exe", lambda: "ffmpeg-test")

    def fake_run(command, **kwargs):
        input_path = command[command.index("-i") + 1]
        assert open(input_path, "rb").read() == first + second
        open(command[-1], "wb").write(b"mp3")
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = meeting_stream_service.finalize_recording_segments(
        db_session,
        meeting.id,
        expected_segments=2,
    )

    assert result["merged"] is True
    assert (tmp_path / f"{meeting.id}.webm").read_bytes() == first + second
    assert db_session.get(Meeting, meeting.id).recording_object_key.endswith(".mp3")


def test_finalize_rejects_a_gap_in_expected_segments(db_session, monkeypatch, tmp_path):
    meeting = _meeting(db_session)
    monkeypatch.setattr(meeting_stream_service, "RECORDING_SEGMENTS_DIR", str(tmp_path))
    monkeypatch.setattr(recording_store, "upload_bytes", lambda *args, **kwargs: None)
    monkeypatch.setattr(recording_store, "download_bytes", lambda *args, **kwargs: None)
    meeting_stream_service.save_recording_segment(meeting.id, 0, b"first")
    meeting_stream_service.save_recording_segment(meeting.id, 2, b"third")

    result = meeting_stream_service.finalize_recording_segments(
        db_session,
        meeting.id,
        expected_segments=3,
    )

    assert result["merged"] is False
    assert result["reason"] == "missing_segments"
