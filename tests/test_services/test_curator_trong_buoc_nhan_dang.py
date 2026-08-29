"""Curator chạy NGAY trong bước nhận dạng, không đợi tới lúc tóm tắt.

Người dùng bấm "Chuyển thành văn bản" và mong đọc được bản đã sửa chính tả kèm màu
vàng/đỏ ngay — chứ không phải bản thô rồi phải bấm thêm "Tóm tắt bằng AI" mới sạch.
"""

from __future__ import annotations

import uuid

import pytest

from src.agents.formatting import Block, Segment, Transcript
from src.services import audio_pipeline_service as aps
from src.services import operation_service


def _seg(**kw) -> Segment:
    base = dict(id="S0", start_ms=0, end_ms=1000, text_raw="me mô ri")
    base.update(kw)
    return Segment(**base)


# --------------------------------------------------------------- ba trạng thái lưu xuống


def test_khong_duoc_router_chon_thi_khong_ghi_provenance():
    """Đoạn dưới ngưỡng: không có tác giả, không tô màu gì cả."""
    seg = _seg(text_cleaned="me mô ri", curator_status="not_routed")
    assert aps._ket_qua_curator(seg) == (None, None)


def test_curator_sua_duoc_thi_ghi_ban_sach_kem_tac_gia():
    seg = _seg(text_cleaned="memory", curator_status="cleaned")
    assert aps._ket_qua_curator(seg) == ("memory", "curator")


def test_curator_bo_tay_van_phai_ghi_de_con_to_do():
    """Đã tốn một lượt DeepSeek mà chữ y nguyên -> vẫn ghi, nếu không nó trông như
    đoạn chưa bao giờ được xét tới và mất luôn tín hiệu ĐỎ."""
    seg = _seg(text_cleaned="me mô ri", curator_status="raw_fallback")
    assert aps._ket_qua_curator(seg) == ("me mô ri", "curator")


def test_deepseek_hong_hoan_toan_thi_van_ghi_dung_ban_tho():
    seg = _seg(text_cleaned="", curator_status="raw_fallback")
    assert aps._ket_qua_curator(seg) == (None, None), "không có bản sạch thì không bịa ra"


# --------------------------------------------------------------- Curator không được làm hỏng job


class _JobGia:
    id = uuid.uuid4()


def _tr(segs: list[Segment]) -> Transcript:
    return Transcript(
        source_type="audio_job",
        source_id=str(_JobGia.id),
        title="t",
        total_duration_sec=1,
        blocks=[Block(id="B1", header="", start_ms=0, end_ms=1000, segments=segs)],
    )


def test_curator_loi_khong_bien_lan_nhan_dang_thanh_cong_thanh_job_loi(monkeypatch):
    """PhoWhisper + diarization là phần đắt nhất và đã xong — Curator hỏng chỉ là mất
    lớp làm sạch, tuyệt đối không được ném lỗi lên làm hỏng cả job."""
    def _no(*a, **k):
        raise RuntimeError("DeepSeek sập")

    monkeypatch.setattr(aps, "curate_segments_sync", _no)
    segs = [_seg()]

    aps._lam_sach_transcript(_tr(segs), _JobGia(), run_id=None)  # không raise

    assert segs[0].text_raw == "me mô ri", "bản thô nguyên vẹn"
    assert aps._ket_qua_curator(segs[0]) == (None, None), "không có bản sạch -> hiển thị như cũ"


def test_nguoi_dung_huy_thi_van_phai_dung_job(monkeypatch):
    """Huỷ là ý người dùng, KHÁC với Curator hỏng — phải nổi lên để job dừng đúng cách."""
    def _huy(*a, **k):
        raise operation_service.OperationCanceled("người dùng huỷ")

    monkeypatch.setattr(aps, "curate_segments_sync", _huy)

    with pytest.raises(operation_service.OperationCanceled):
        aps._lam_sach_transcript(_tr([_seg()]), _JobGia(), run_id=None)


def test_transcript_rong_thi_khong_goi_curator(monkeypatch):
    goi = []
    monkeypatch.setattr(aps, "curate_segments_sync", lambda *a, **k: goi.append(1))

    aps._lam_sach_transcript(_tr([]), _JobGia(), run_id=None)

    assert goi == [], "không có đoạn nào thì đừng tốn một lượt gọi model"


# --------------------------------------------------------------- không làm sạch hai lần

from src.db.enums import AudioJobStatus, UserRole  # noqa: E402
from src.db.models import AudioJob, TranscriptSegment, User  # noqa: E402


def _job_that(db, provenance: str | None):
    u = User(email=f"{uuid.uuid4().hex[:8]}@e.com", full_name="U", role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    j = AudioJob(user_id=u.id, title="J", status=AudioJobStatus.DONE, source_object_key="a.mp3")
    db.add(j)
    db.flush()
    db.add(TranscriptSegment(
        job_id=j.id, start_ms=0, end_ms=1000,
        text_raw="me mô ri", text_cleaned="memory", text_cleaned_by=provenance,
    ))
    db.commit()
    return j


def _bat_skip(monkeypatch) -> dict:
    """Chặn ở ranh giới graph, ghi lại `skip_curator` mà `_summarize` truyền vào."""
    thay: dict = {}

    async def _pipeline(tr, on_step=None, skip_curator=False):
        thay["skip_curator"] = skip_curator
        return {"summary": [], "highlights": [], "facts": [], "critiques": []}

    monkeypatch.setattr(aps, "run_meeting_pipeline", _pipeline)
    monkeypatch.setattr(aps, "_xoa_ket_qua_tom_tat", lambda *a, **k: None)
    monkeypatch.setattr(aps, "_ghi_ket_qua", lambda *a, **k: None)
    return thay


def test_transcript_da_sach_thi_bo_qua_curator_o_buoc_tom_tat(db_session, monkeypatch):
    """Gọi lại Curator là trả tiền LLM lần hai cho cùng đầu vào — và tệ hơn, là chấm điểm
    router trên văn bản ĐÃ SẠCH, lệch hẳn phân bố mà Risk Assessor được train."""
    thay = _bat_skip(monkeypatch)
    job = _job_that(db_session, provenance="curator")

    aps._summarize(db_session, job)

    assert thay["skip_curator"] is True


def test_transcript_cu_chua_co_provenance_thi_van_lam_sach_o_buoc_tom_tat(db_session, monkeypatch):
    """Job nhận dạng TRƯỚC khi Curator được đưa lên bước nhận dạng vẫn phải được làm sạch."""
    thay = _bat_skip(monkeypatch)
    job = _job_that(db_session, provenance=None)

    aps._summarize(db_session, job)

    assert thay["skip_curator"] is False
