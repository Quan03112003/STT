"""Nhận dạng lại cuộc họp — chạy STT theo TỪNG track mic, giữ nguyên `speaker_user_id`.

Bối cảnh: bản ghi cuộc họp có MP3 nhưng 0 segment thì trước đây không có đường nào chạy lại
STT — cả hai nút "Nhận dạng lại" và "Tóm tắt lại" đều chết, bản ghi thành vô dụng.
"""

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src.core.exceptions import BadRequestError, ForbiddenError
from src.db.enums import MeetingStatus, UserRole
from src.db.models import Meeting, MeetingParticipant, TranscriptSegment, User
from src.services import meeting_transcript_service


class _Doan:
    def __init__(self, start_ms: int, end_ms: int, text: str) -> None:
        self.start_ms = start_ms
        self.end_ms = end_ms
        self.text = text


def _user(db, email: str) -> User:
    u = User(email=email, full_name=email.split("@")[0], role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def _meeting(db, host: User) -> Meeting:
    m = Meeting(
        host_id=host.id,
        title="Họp thử",
        room_name=f"P-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db.add(m)
    db.flush()
    return m


@pytest.fixture
def _stt_gia(monkeypatch):
    """STT giả — test này kiểm luồng ghép/định danh, không kiểm chất lượng nhận dạng."""
    def fake(path: str):
        return None, [_Doan(0, 1000, f"noi dung tu {Path(path).stem}")]

    import src.services.transcription as transcription

    monkeypatch.setattr(transcription, "transcribe_audio_with_segments", fake)
    return fake


def _co_mp3(monkeypatch, cho_user_ids: set, tmp_path: Path):
    """Giả lập: chỉ những user trong `cho_user_ids` mới có file mic."""
    def fake(meeting_id, user_id):
        if user_id not in cho_user_ids:
            return None, False
        p = tmp_path / f"{user_id}.mp3"
        p.write_bytes(b"fake-mp3")
        return p, False

    monkeypatch.setattr(meeting_transcript_service, "_tai_mp3_nguoi_noi", fake)


def test_chi_host_duoc_nhan_dang_lai(db_session, _stt_gia):
    host = _user(db_session, "host-rt@example.com")
    khach = _user(db_session, "khach-rt@example.com")
    m = _meeting(db_session, host)
    db_session.add(
        MeetingParticipant(meeting_id=m.id, person_id=uuid.uuid4(), user_id=khach.id,
                           joined_at=datetime.now(UTC))
    )
    db_session.commit()

    with pytest.raises(ForbiddenError):
        meeting_transcript_service.retranscribe_meeting(db_session, khach, m.id)


def test_khong_co_file_nao_thi_bao_loi_ro_rang(db_session, monkeypatch, tmp_path, _stt_gia):
    host = _user(db_session, "host-noaudio@example.com")
    m = _meeting(db_session, host)
    db_session.commit()
    _co_mp3(monkeypatch, set(), tmp_path)

    with pytest.raises(BadRequestError) as loi:
        meeting_transcript_service.retranscribe_meeting(db_session, host, m.id)
    assert "ghi âm" in str(loi.value)


def test_giu_nguyen_speaker_user_id_cua_tung_nguoi(db_session, monkeypatch, tmp_path, _stt_gia):
    """Điểm cốt lõi: nhận dạng lại KHÔNG được đánh đổi danh tính thật lấy SPEAKER_00."""
    host = _user(db_session, "host-id@example.com")
    khach = _user(db_session, "khach-id@example.com")
    m = _meeting(db_session, host)
    db_session.add(
        MeetingParticipant(meeting_id=m.id, person_id=uuid.uuid4(), user_id=khach.id,
                           joined_at=datetime.now(UTC))
    )
    db_session.commit()
    _co_mp3(monkeypatch, {host.id, khach.id}, tmp_path)

    meeting_transcript_service.retranscribe_meeting(db_session, host, m.id)

    doan = db_session.query(TranscriptSegment).filter_by(meeting_id=m.id).all()
    assert {d.speaker_user_id for d in doan} == {host.id, khach.id}
    # Không đoạn nào rơi về nhãn suy đoán kiểu SPEAKER_00.
    assert all(d.speaker_user_id is not None for d in doan)


def test_chay_lai_khong_nhan_ban_segment(db_session, monkeypatch, tmp_path, _stt_gia):
    host = _user(db_session, "host-dup@example.com")
    m = _meeting(db_session, host)
    db_session.commit()
    _co_mp3(monkeypatch, {host.id}, tmp_path)

    meeting_transcript_service.retranscribe_meeting(db_session, host, m.id)
    lan_1 = db_session.query(TranscriptSegment).filter_by(meeting_id=m.id).count()
    meeting_transcript_service.retranscribe_meeting(db_session, host, m.id)
    lan_2 = db_session.query(TranscriptSegment).filter_by(meeting_id=m.id).count()

    assert lan_1 == lan_2, "chạy lại phải GHI ĐÈ segment cũ, không cộng dồn"


def test_offset_lay_tu_segment_cu_khi_mat_anchor(db_session, monkeypatch, tmp_path, _stt_gia):
    """Đĩa local mất sau redeploy -> không còn anchor, nhưng DB còn segment cũ để suy ra mốc."""
    host = _user(db_session, "host-offset@example.com")
    m = _meeting(db_session, host)
    db_session.add(
        TranscriptSegment(
            meeting_id=m.id, start_ms=5000, end_ms=6000,
            text_raw="cu", speaker_user_id=host.id, speaker_label="Host",
        )
    )
    db_session.commit()

    assert meeting_transcript_service._offset_da_biet(db_session, m.id, host.id) == 5000


def test_khong_co_gi_thi_offset_ve_0(db_session):
    host = _user(db_session, "host-zero@example.com")
    m = _meeting(db_session, host)
    db_session.commit()
    assert meeting_transcript_service._offset_da_biet(db_session, m.id, host.id) == 0
