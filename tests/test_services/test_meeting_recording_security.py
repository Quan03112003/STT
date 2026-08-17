"""Path traversal → 404; 403 ngoài phòng → 404; meta không nhân bản transcript."""

import uuid

import pytest

from src.core.exceptions import NotFoundError
from src.db.enums import MeetingStatus, UserRole
from src.db.models import Meeting, User
from src.security.install import install_security_hooks
from src.security.paths import parse_meeting_id, safe_meeting_dir
from src.services import meeting_speaker_service


def test_meeting_id_khong_phai_uuid_thi_404():
    with pytest.raises(NotFoundError):
        parse_meeting_id("../etc/passwd")
    with pytest.raises(NotFoundError):
        safe_meeting_dir("..\\windows\\system32")


def test_uuid_hop_le_nam_trong_thu_muc_ghi_am(tmp_path):
    mid = uuid.uuid4()
    path = safe_meeting_dir(mid, root=tmp_path)
    assert path == (tmp_path / str(mid)).resolve()


def test_nguoi_ngoai_phong_thanh_404(db_session):
    install_security_hooks()
    host = User(email="host-rec@example.com", full_name="Host", role=UserRole.USER, is_active=True)
    other = User(email="out-rec@example.com", full_name="Out", role=UserRole.USER, is_active=True)
    db_session.add_all([host, other])
    db_session.commit()
    meeting = Meeting(
        host_id=host.id,
        title="Họp",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db_session.add(meeting)
    db_session.commit()

    with pytest.raises(NotFoundError):
        meeting_speaker_service._require_member(db_session, other, meeting.id)


def test_write_meta_khong_nhan_ban_transcript(tmp_path, monkeypatch):
    install_security_hooks()
    mid, uid = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(meeting_speaker_service, "SPEAKERS_ROOT", tmp_path)
    meeting_speaker_service._write_meta(mid, uid, start_ms=0, end_ms=10, segments=[{"text": "x"}])
    files = list(tmp_path.rglob("*.json"))
    assert len(files) == 1
    assert "segments" not in files[0].read_text(encoding="utf-8")


def test_retention_xoa_mp3_cu(tmp_path, monkeypatch):
    from src.security import recording_store

    monkeypatch.setattr(recording_store, "RECORDINGS_ROOT", tmp_path)
    old = tmp_path / str(uuid.uuid4()) / "mix.mp3"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"xx")
    import os
    os.utime(old, (1_000_000, 1_000_000))
    n = recording_store.purge_older_than(days=1)
    assert n == 1
    assert not old.exists()
