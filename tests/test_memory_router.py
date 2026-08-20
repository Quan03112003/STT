"""Case dữ liệu bước A — `memory_router`. Không gọi LLM, không đụng chat_service."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from src.db.enums import AudioJobStatus, MeetingStatus, UserRole
from src.db.models import (
    AudioJob,
    Meeting,
    MeetingParticipant,
    Person,
    SummaryItem,
    TranscriptSegment,
    User,
)
from src.services.memory_router import (
    can_lay_episodic,
    ghep_khoi_episodic,
    lay_cua_so_segment,
    lay_tom_tat_episodic,
    phan_loai_ngu_canh,
)


def _user(db, email: str) -> User:
    user = User(email=email, full_name=email.split("@")[0], role=UserRole.USER, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _job(db, user: User, title: str = "hop-db") -> AudioJob:
    job = AudioJob(
        user_id=user.id,
        title=title,
        source_object_key=f"audio/{uuid.uuid4()}.mp3",
        status=AudioJobStatus.DONE,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def _meeting(db, host: User) -> Meeting:
    meeting = Meeting(
        host_id=host.id,
        title="Họp sprint",
        room_name=f"PHONG-{uuid.uuid4().hex[:8]}",
        status=MeetingStatus.ENDED,
    )
    db.add(meeting)
    db.commit()
    db.refresh(meeting)
    return meeting


def _them_thanh_vien(db, meeting: Meeting, user: User) -> None:
    person = Person(full_name=user.full_name, user_id=user.id, embedding=None, voiceprint_sample_count=0)
    db.add(person)
    db.flush()
    db.add(
        MeetingParticipant(
            meeting_id=meeting.id,
            person_id=person.id,
            user_id=user.id,
            joined_at=datetime.now(UTC),
        )
    )
    db.commit()


def _summary_job(db, job: AudioJob, *pairs: tuple[str, str]) -> None:
    for i, (topic, content) in enumerate(pairs):
        db.add(
            SummaryItem(
                job_id=job.id,
                order_index=i,
                topic=topic,
                content=content,
                confidence=1.0,
            )
        )
    db.commit()


def _summary_meeting(db, meeting: Meeting, *pairs: tuple[str, str]) -> None:
    for i, (topic, content) in enumerate(pairs):
        db.add(
            SummaryItem(
                meeting_id=meeting.id,
                order_index=i,
                topic=topic,
                content=content,
                confidence=1.0,
            )
        )
    db.commit()


def _seg_job(db, job: AudioJob, start_ms: int, text: str, speaker: str = "Nam") -> None:
    db.add(
        TranscriptSegment(
            job_id=job.id,
            chunk_index=0,
            start_ms=start_ms,
            end_ms=start_ms + 4000,
            text_raw=text,
            text_cleaned=text,
            speaker_label=speaker,
        )
    )
    db.commit()


# --- A1: rule phân loại (doc 19a §6) ---


@pytest.mark.parametrize(
    "case_id,query,job,conv,expected",
    [
        ("R1", "dự án này đã chốt những gì?", False, False, "semantic"),
        ("R2", "đã chốt những gì?", True, False, "semantic"),
        ("R3", "hôm đó mọi người tranh luận thế nào về database?", True, False, "episodic"),
        ("R4", "nghe lại đoạn phút 3", True, False, "episodic"),
        ("R5", "hôm đó tranh luận thế nào?", False, False, "semantic"),
        ("R6", "vậy còn cái đó thì sao?", False, True, "semantic"),
        ("R7", "tóm tắt file này", True, False, "hybrid"),
        ("R8", "ai nhận việc deadline tuần sau?", True, False, "semantic"),
        ("R9", "hôm đó đã chốt database chưa?", True, False, "semantic"),
        ("R10", "biên bản lúc mọi người nói về Postgres", True, False, "episodic"),
    ],
    ids=["R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10"],
)
def test_phan_loai_ngu_canh_bang_du_lieu(case_id, query, job, conv, expected):
    job_id = uuid.uuid4() if job else None
    conversation_id = uuid.uuid4() if conv else None
    assert phan_loai_ngu_canh(query, job_id=job_id, conversation_id=conversation_id) == expected


def test_R11_job_thang_conversation_id():
    kind = phan_loai_ngu_canh(
        "hôm đó tranh luận thế nào?",
        job_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
    )
    assert kind == "episodic"


def test_R12_can_lay_episodic():
    assert can_lay_episodic("episodic") is True
    assert can_lay_episodic("hybrid") is True
    assert can_lay_episodic("semantic") is False
    assert can_lay_episodic("short_term_only") is False


# --- A4: ghép khối ---


def test_G1_ghep_hai_khoi():
    out = ghep_khoi_episodic("Chốt Postgres", "[03:00] Nam: tranh luận database")
    assert "TOM TAT CUOC HOP/FILE" in out
    assert "Chốt Postgres" in out
    assert "DOAN GAN CAU HOI" in out
    assert "database" in out


def test_G2_ghep_rong_ca_hai():
    assert ghep_khoi_episodic("", "") == ""
    assert ghep_khoi_episodic("  ", None or "") == ""


def test_G3_ghep_chi_tom_tat():
    out = ghep_khoi_episodic("Ý 1", "")
    assert "TOM TAT CUOC HOP/FILE" in out
    assert "DOAN GAN CAU HOI" not in out


# --- A2: tóm tắt + ACL ---


def test_S1_chu_job_doc_duoc_tom_tat(db_session):
    chu = _user(db_session, "chu-s1@example.com")
    job = _job(db_session, chu)
    _summary_job(db_session, job, ("Database", "Tranh luận Postgres vs MySQL"))
    out = lay_tom_tat_episodic(db_session, chu.id, job_id=job.id)
    assert "Postgres" in out
    assert "Database" in out


def test_S2_user_khac_khong_doc_tom_tat_job(db_session):
    chu = _user(db_session, "chu-s2@example.com")
    khac = _user(db_session, "khac-s2@example.com")
    job = _job(db_session, chu)
    _summary_job(db_session, job, ("Bi mật", "Ngân sách 50 triệu"))
    assert lay_tom_tat_episodic(db_session, khac.id, job_id=job.id) == ""


def test_S3_thieu_nguon_hoac_hai_nguon(db_session):
    chu = _user(db_session, "chu-s3@example.com")
    job = _job(db_session, chu)
    meeting = _meeting(db_session, chu)
    _summary_job(db_session, job, ("A", "nội dung A"))
    assert lay_tom_tat_episodic(db_session, chu.id) == ""
    assert lay_tom_tat_episodic(db_session, chu.id, job_id=job.id, meeting_id=meeting.id) == ""


def test_S4_host_doc_tom_tat_hop_ngoai_khong(db_session):
    host = _user(db_session, "host-s4@example.com")
    ngoai = _user(db_session, "ngoai-s4@example.com")
    meeting = _meeting(db_session, host)
    _summary_meeting(db_session, meeting, ("Sprint", "Nam nhận docs"))
    assert "Nam nhận docs" in lay_tom_tat_episodic(db_session, host.id, meeting_id=meeting.id)
    assert lay_tom_tat_episodic(db_session, ngoai.id, meeting_id=meeting.id) == ""


def test_S5_thanh_vien_hop_doc_duoc(db_session):
    host = _user(db_session, "host-s5@example.com")
    mem = _user(db_session, "mem-s5@example.com")
    meeting = _meeting(db_session, host)
    _them_thanh_vien(db_session, meeting, mem)
    _summary_meeting(db_session, meeting, ("Quyết", "Dùng DeepSeek"))
    assert "DeepSeek" in lay_tom_tat_episodic(db_session, mem.id, meeting_id=meeting.id)


# --- A3: cửa sổ segment ---


def test_W1_chon_doan_khop_khong_dump_hay(db_session):
    chu = _user(db_session, "chu-w1@example.com")
    job = _job(db_session, chu)
    _seg_job(db_session, job, 1000, "hãy.")
    _seg_job(db_session, job, 180_000, "Mọi người tranh luận chọn database Postgres")
    _seg_job(db_session, job, 240_000, "Rồi chuyển sang chủ đề khác về cafe")
    out = lay_cua_so_segment(
        db_session,
        chu.id,
        job_id=job.id,
        query="hôm đó tranh luận database",
    )
    assert "database" in out.lower()
    assert "03:00" in out
    assert "hãy." not in out
    assert "cafe" not in out


def test_W2_khong_khop_tu_khong_dump_file(db_session):
    chu = _user(db_session, "chu-w2@example.com")
    job = _job(db_session, chu)
    _seg_job(db_session, job, 0, "xin chào cả nhóm")
    _seg_job(db_session, job, 5000, "hãy.")
    _seg_job(db_session, job, 9000, "ok mình vào việc")
    assert lay_cua_so_segment(db_session, chu.id, job_id=job.id, query="xyzzy-khong-ton-tai") == ""


def test_W3_user_khac_khong_lay_segment(db_session):
    chu = _user(db_session, "chu-w3@example.com")
    khac = _user(db_session, "khac-w3@example.com")
    job = _job(db_session, chu)
    _seg_job(db_session, job, 0, "tranh luận database nội bộ")
    assert lay_cua_so_segment(db_session, khac.id, job_id=job.id, query="database") == ""


def test_W4_tran_ky_tu_khong_lay_het(db_session):
    chu = _user(db_session, "chu-w4@example.com")
    job = _job(db_session, chu)
    for i in range(12):
        _seg_job(
            db_session,
            job,
            i * 10_000,
            f"database đoạn {i} " + ("nội dung dài " * 40),
        )
    out = lay_cua_so_segment(
        db_session,
        chu.id,
        job_id=job.id,
        query="database",
        max_chars=400,
    )
    assert out
    assert len(out) <= 400
    assert "đoạn 11" not in out


def test_W5_conversation_id_khong_mo_segment(db_session):
    chu = _user(db_session, "chu-w5@example.com")
    job = _job(db_session, chu)
    _seg_job(db_session, job, 0, "tranh luận database")
    assert (
        lay_cua_so_segment(
            db_session,
            chu.id,
            query="hôm đó tranh luận database",
        )
        == ""
    )
