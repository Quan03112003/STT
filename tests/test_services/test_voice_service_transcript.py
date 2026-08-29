"""Kiểm `voice_service.update_transcript` — đặt tên người nói + nối vân giọng.

Trích embedding thật (sherpa-onnx) và tải audio thật (R2) không chạy trong test — monkeypatch
`_thu_tai_pcm_goc`/`_thu_noi_van_giong` ở đúng ranh giới đó, giữ lại toàn bộ logic thật của
`update_transcript`/`_dat_ten_nguoi_noi` (query, UPDATE, build response).
"""

import pytest

from src.core.exceptions import NotFoundError
from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, Person, TranscriptSegment, User
from src.models.voice import SegmentTextEdit, TranscriptEditRequest
from src.services import voice_service
from src.services.voiceprint_service import GanNhanKetQua, PersonCandidate


def _user(db, email: str = "thuky@example.com") -> User:
    u = User(email=email, full_name="Thư Ký", role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def _job(db, user: User) -> AudioJob:
    job = AudioJob(
        user_id=user.id, title="Họp", status=AudioJobStatus.DONE, source_object_key="audio/x.mp3"
    )
    db.add(job)
    db.flush()
    return job


def _segment(db, job: AudioJob, nhan: str | None, start_ms: int = 0) -> TranscriptSegment:
    seg = TranscriptSegment(
        job_id=job.id, start_ms=start_ms, end_ms=start_ms + 3000,
        text_raw="nội dung gốc", speaker_label=nhan,
    )
    db.add(seg)
    db.flush()
    return seg


def _khong_co_pcm(job: AudioJob) -> None:
    return None


def _pcm_gia() -> object:
    return object()


def _van_giong_that_bai(db, user_id, pcm, segs, ten) -> None:
    return None


def test_bypass_stt_ghi_o_job_va_khong_gia_confidence(db_session):
    user = _user(db_session, "bypass@example.com")
    job = _job(db_session, user)
    segment = _segment(db_session, job, "SPEAKER_00")
    segment.confidence = None
    db_session.commit()

    response = voice_service.bo_qua_do_tin_cay_stt(db_session, user.id, job.id)

    db_session.refresh(job)
    db_session.refresh(segment)
    assert response.stt_confidence_bypassed is True
    assert job.stt_confidence_bypassed is True
    assert segment.confidence is None


def test_bypass_stt_khong_cho_phep_chu_job_khac(db_session):
    owner = _user(db_session, "owner-bypass@example.com")
    attacker = _user(db_session, "attacker-bypass@example.com")
    job = _job(db_session, owner)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    with pytest.raises(NotFoundError):
        voice_service.bo_qua_do_tin_cay_stt(db_session, attacker.id, job.id)

    db_session.refresh(job)
    assert job.stt_confidence_bypassed is False


def test_khong_co_pcm_thi_chi_doi_ten_hien_thi(db_session, monkeypatch):
    user = _user(db_session)
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", _khong_co_pcm)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id, TranscriptEditRequest(speaker_names={"SPEAKER_00": "Anh Tiến"})
    )

    assert resp.segments[0].speaker_label == "Anh Tiến"
    assert resp.speaker_assignments == []

    seg = db_session.query(TranscriptSegment).filter_by(job_id=job.id).first()
    assert seg.speaker_person_id is None


def test_voiceprint_loi_thi_fallback_doi_hien_thi(db_session, monkeypatch):
    user = _user(db_session, "b@example.com")
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    def pcm_gia(job: AudioJob) -> object:
        return _pcm_gia()

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", pcm_gia)
    monkeypatch.setattr(voice_service, "_thu_noi_van_giong", _van_giong_that_bai)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id, TranscriptEditRequest(speaker_names={"SPEAKER_00": "Chị Lan"})
    )

    assert resp.segments[0].speaker_label == "Chị Lan"
    assert resp.speaker_assignments == []


def test_manual_override_clears_automatic_voice_suggestion(db_session, monkeypatch):
    user = _user(db_session, "manual-override@example.com")
    job = _job(db_session, user)
    suggested = Person(full_name="Nguyễn Đức Hải", embedding=None, voiceprint_sample_count=1)
    db_session.add(suggested)
    db_session.flush()
    segment = _segment(db_session, job, "SPEAKER_00")
    segment.speaker_suggested_person_id = suggested.id
    segment.speaker_match_confidence = 0.91
    db_session.commit()
    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", _khong_co_pcm)

    response = voice_service.update_transcript(
        db_session,
        user.id,
        job.id,
        TranscriptEditRequest(speaker_names={"SPEAKER_00": "Nguyễn Công Hoàng"}),
    )

    db_session.refresh(segment)
    assert response.segments[0].speaker_label == "Nguyễn Công Hoàng"
    assert segment.speaker_suggested_person_id is None
    assert segment.speaker_match_confidence is None
    assert segment.speaker_person_id is None


def test_get_transcript_exposes_voice_suggestion_to_editor(db_session):
    user = _user(db_session, "suggestion-dto@example.com")
    job = _job(db_session, user)
    person = Person(full_name="Phạm Thị Thanh Mai", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.flush()
    segment = _segment(db_session, job, "SPEAKER_02")
    segment.speaker_suggested_person_id = person.id
    segment.speaker_match_confidence = 0.84
    db_session.commit()

    response = voice_service.get_transcript(db_session, user.id, job.id)

    assert response.segments[0].suggested_person_id == person.id
    assert response.segments[0].suggested_name == "Phạm Thị Thanh Mai"
    assert response.segments[0].speaker_match_confidence == 0.84
    assert response.segments[0].speaker_match_status == "high_confidence"


def test_voiceprint_thanh_cong_thi_ghi_person_id_va_tra_ve_assignment(db_session, monkeypatch):
    user = _user(db_session, "c@example.com")
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00")
    db_session.commit()

    person = Person(full_name="Anh Tiến", embedding=None, voiceprint_sample_count=1)
    db_session.add(person)
    db_session.flush()
    gia_lap = GanNhanKetQua(
        person=person,
        auto_assigned=True,
        candidates=[PersonCandidate(person_id=person.id, full_name="Anh Tiến", similarity=0.9)],
    )

    def pcm_gia(job: AudioJob) -> object:
        return _pcm_gia()

    def van_giong_thanh_cong(db, user_id, pcm, segs, ten) -> GanNhanKetQua:
        return gia_lap

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", pcm_gia)
    monkeypatch.setattr(voice_service, "_thu_noi_van_giong", van_giong_thanh_cong)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id, TranscriptEditRequest(speaker_names={"SPEAKER_00": "Anh Tiến"})
    )

    assert resp.segments[0].speaker_label == "Anh Tiến"
    assert len(resp.speaker_assignments) == 1
    gan = resp.speaker_assignments[0]
    assert gan.speaker_label == "SPEAKER_00"
    assert gan.assigned_person_id == person.id
    assert gan.auto_assigned is True
    assert len(gan.candidates) == 1

    seg = db_session.query(TranscriptSegment).filter_by(job_id=job.id).first()
    assert seg.speaker_person_id == person.id


def test_hai_nhan_khac_nhau_xu_ly_doc_lap(db_session, monkeypatch):
    user = _user(db_session, "d@example.com")
    job = _job(db_session, user)
    _segment(db_session, job, "SPEAKER_00", start_ms=0)
    _segment(db_session, job, "SPEAKER_01", start_ms=5000)
    db_session.commit()

    monkeypatch.setattr(voice_service, "_thu_tai_pcm_goc", _khong_co_pcm)

    resp = voice_service.update_transcript(
        db_session, user.id, job.id,
        TranscriptEditRequest(speaker_names={"SPEAKER_00": "Anh Tiến", "SPEAKER_01": "Chị Lan"}),
    )

    nhan_theo_ten = {s.speaker_label for s in resp.segments}
    assert nhan_theo_ten == {"Anh Tiến", "Chị Lan"}


def test_sua_noi_dung_van_hoat_dong_binh_thuong(db_session):
    user = _user(db_session, "e@example.com")
    job = _job(db_session, user)
    seg = _segment(db_session, job, None)
    db_session.commit()

    resp = voice_service.update_transcript(
        db_session, user.id, job.id,
        TranscriptEditRequest(segments=[SegmentTextEdit(id=seg.id, text="nội dung đã sửa")]),
    )

    assert resp.segments[0].text == "nội dung đã sửa"


# ---------------------------------------------------------------------------
# Xuất xứ Curator trên API transcript (RAW + span màu vàng)
# ---------------------------------------------------------------------------


def _segment_curator(db, job: AudioJob) -> TranscriptSegment:
    seg = TranscriptSegment(
        job_id=job.id,
        start_ms=0,
        end_ms=13000,
        text_raw="em đang dùng me mô ri cho ai dần",
        text_cleaned="em đang dùng memory cho agent",
        text_cleaned_by="curator",
        confidence=0.22,
        words=[
            {"text": "em", "start_ms": 100, "end_ms": 200, "p": 0.95},
            {"text": "đang", "start_ms": 200, "end_ms": 300, "p": 0.93},
            {"text": "dùng", "start_ms": 300, "end_ms": 400, "p": 0.91},
            {"text": "me", "start_ms": 12100, "end_ms": 12250, "p": 0.31},
            {"text": "mô", "start_ms": 12250, "end_ms": 12420, "p": 0.22},
            {"text": "ri", "start_ms": 12420, "end_ms": 12680, "p": 0.44},
            {"text": "cho", "start_ms": 12700, "end_ms": 12800, "p": 0.90},
            {"text": "ai", "start_ms": 12800, "end_ms": 12900, "p": 0.30},
            {"text": "dần", "start_ms": 12900, "end_ms": 13000, "p": 0.33},
        ],
    )
    db.add(seg)
    db.flush()
    return seg


def test_transcript_tra_ve_xuat_xu_curator_tung_chu(db_session):
    """UI cần biết CHỮ NÀO Curator sửa, không phải 'cả đoạn có thay đổi'."""
    user = _user(db_session, "span@example.com")
    job = _job(db_session, user)
    _segment_curator(db_session, job)
    db_session.commit()

    response = voice_service.get_transcript(db_session, user.id, job.id)
    seg = response.segments[0]

    assert seg.text == "em đang dùng memory cho agent"
    assert seg.text_raw == "em đang dùng me mô ri cho ai dần", "bản thô KHÔNG bị ghi đè"
    assert seg.curator_called is True
    assert seg.text_cleaned_by == "curator"
    sua = [s for s in seg.curator_spans if s.status == "curator_corrected"]
    assert [s.text for s in sua] == ["memory", "agent"]
    assert sua[0].raw_text == "me mô ri"
    assert (sua[0].start_ms, sua[0].end_ms) == (12100, 12680), "hợp mốc của 'me mô ri'"


def test_transcript_cu_khong_co_ban_sach_van_hien_thi_nhu_truoc(db_session):
    """Job cũ: không `text_cleaned` -> không span, FE giữ nguyên đường tô đỏ theo `words`."""
    user = _user(db_session, "cu@example.com")
    job = _job(db_session, user)
    seg = _segment(db_session, job, None)
    seg.words = [{"text": "nội", "start_ms": 0, "end_ms": 500, "p": 0.2}]
    db_session.commit()

    response = voice_service.get_transcript(db_session, user.id, job.id)

    assert response.segments[0].curator_spans is None
    assert response.segments[0].curator_called is False
    assert response.segments[0].words, "vẫn còn dữ liệu từng từ để tô đỏ"


def test_ban_nguoi_dung_sua_khong_bi_trinh_bay_thanh_curator_sua(db_session):
    """Người dùng gõ chữ khác bản thô — KHÔNG được tô vàng như thể AI sửa."""
    user = _user(db_session, "human-span@example.com")
    job = _job(db_session, user)
    seg = _segment_curator(db_session, job)
    seg.text_cleaned = "em đang dùng bộ nhớ cho tác tử"
    seg.text_cleaned_by = "human"
    db_session.commit()

    response = voice_service.get_transcript(db_session, user.id, job.id)
    item = response.segments[0]

    assert item.text == "em đang dùng bộ nhớ cho tác tử", "vẫn hiển thị bản người dùng"
    assert item.curator_spans is None, "không có span vàng cho chữ người dùng tự gõ"
    assert item.curator_called is False
    assert item.text_cleaned_by == "human"


def test_dong_lich_su_khong_ro_tac_gia_thi_khong_doan_la_curator(db_session):
    """`text_cleaned_by IS NULL` (trước khi có cột) -> hiển thị bình thường, KHÔNG vàng."""
    user = _user(db_session, "legacy-span@example.com")
    job = _job(db_session, user)
    seg = _segment_curator(db_session, job)
    seg.text_cleaned_by = None
    db_session.commit()

    item = voice_service.get_transcript(db_session, user.id, job.id).segments[0]

    assert item.text == "em đang dùng memory cho agent", "text cũ vẫn hiện đủ"
    assert item.curator_spans is None
    assert item.curator_called is False


def test_luu_sua_tay_ghi_tac_gia_la_human(db_session):
    """Đường ghi của NGƯỜI phải đóng dấu provenance, nếu không lượt sau sẽ tô vàng nhầm."""
    from src.models.voice import SegmentTextEdit, TranscriptEditRequest

    user = _user(db_session, "human-write@example.com")
    job = _job(db_session, user)
    seg = _segment_curator(db_session, job)
    db_session.commit()

    voice_service.update_transcript(
        db_session,
        user.id,
        job.id,
        TranscriptEditRequest(
            segments=[SegmentTextEdit(id=seg.id, text="em đang dùng bộ nhớ cho tác tử")],
            speaker_names={},
        ),
    )

    db_session.refresh(seg)
    assert seg.text_cleaned == "em đang dùng bộ nhớ cho tác tử"
    assert seg.text_cleaned_by == "human", "Curator không được nhận công của người dùng"
    assert seg.text_raw == "em đang dùng me mô ri cho ai dần", "bản thô bất khả xâm phạm"


def test_deepseek_khong_sua_duoc_thi_bao_do_chu_khong_im_lang(db_session):
    """Đã qua router + DeepSeek nhưng chữ y nguyên -> `curator_unresolved` bật (tô ĐỎ)."""
    user = _user(db_session, "unresolved@example.com")
    job = _job(db_session, user)
    seg = _segment_curator(db_session, job)
    seg.text_cleaned = seg.text_raw          # DeepSeek trả về y nguyên
    seg.text_cleaned_by = "curator"
    db_session.commit()

    item = voice_service.get_transcript(db_session, user.id, job.id).segments[0]

    assert item.curator_unresolved is True, "rủi ro chưa xử lý phải nhìn thấy được"
    assert item.curator_called is False, "không sửa gì thì không phải 'Curator đã sửa'"
    assert item.curator_spans is None, "không có gì đổi thì không có span vàng"


def test_doan_duoi_nguong_khong_bi_bao_do_oan(db_session):
    """Chưa từng qua router (provenance NULL) KHÁC với 'đã qua mà bó tay'."""
    user = _user(db_session, "notrouted@example.com")
    job = _job(db_session, user)
    seg = _segment_curator(db_session, job)
    seg.text_cleaned = None
    seg.text_cleaned_by = None
    db_session.commit()

    item = voice_service.get_transcript(db_session, user.id, job.id).segments[0]

    assert item.curator_unresolved is False
    assert item.curator_called is False
