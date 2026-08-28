"""Quy tắc sản phẩm: cảnh báo độ tin cậy thấp là TƯ VẤN, không bao giờ chặn tóm tắt.

Trước đây `POST /voice/jobs/{id}/summarize` trả 409 khi job bật `for_contract` và transcript
còn đoạn `needs_review=True` (hoặc thiếu hẳn metadata độ tin cậy). Người dùng bị kẹt: muốn
tóm tắt thì phải soát hết cảnh báo trước.

Các test dưới đây khoá lại hành vi mới — tóm tắt chỉ còn bị chặn vì lý do KỸ THUẬT thật.
"""


import pytest

from src.api.endpoints import voice as voice_endpoint
from src.core.exceptions import BadRequestError
from src.db.enums import AudioJobStatus, UserRole
from src.db.models import AudioJob, TranscriptSegment, User


def _user(db, email: str = "nguoi-dung@example.com") -> User:
    u = User(email=email, full_name="Người dùng", role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def _job(db, user: User, *, for_contract: bool, status=AudioJobStatus.DONE) -> AudioJob:
    job = AudioJob(
        user_id=user.id,
        title="Họp",
        status=status,
        source_object_key="audio/x.mp3",
        for_contract=for_contract,
    )
    db.add(job)
    db.flush()
    return job


def _doan_nghe_khong_ro(db, job: AudioJob, so_doan: int) -> None:
    for i in range(so_doan):
        db.add(
            TranscriptSegment(
                job_id=job.id,
                start_ms=i * 1000,
                end_ms=i * 1000 + 900,
                text_raw=f"đoạn {i}",
                confidence=0.1,
                needs_review=True,
            )
        )
    db.flush()


@pytest.fixture
def khong_dung_hang_doi(monkeypatch):
    """Chặn RQ: ta chỉ quan tâm endpoint có ném lỗi hay không, không quan tâm job chạy ra sao."""
    da_goi: list = []

    def _gia(db, job_id, ham):
        da_goi.append((job_id, ham))
        return voice_endpoint.voice_service.get_job(db, db.get(AudioJob, job_id).user_id, job_id)

    monkeypatch.setattr(voice_endpoint, "_dat_vao_hang_doi", _gia)
    return da_goi


def test_nam_canh_bao_chua_xu_ly_van_tom_tat_duoc(db_session, khong_dung_hang_doi):
    """§19.1 + §19.2 — 5 cảnh báo chưa soát KHÔNG chặn tóm tắt.

    Dùng `for_contract=True` vì đó là trường hợp DUY NHẤT từng bị chặn: nếu cổng chặn còn
    sót lại ở đâu đó, nó sẽ lộ ra chính ở đây.
    """
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    _doan_nghe_khong_ro(db_session, job, 5)
    db_session.commit()

    voice_endpoint.start_summarize(db_session, user, job.id)

    assert len(khong_dung_hang_doi) == 1, "tóm tắt phải được xếp hàng, không bị chặn"


def test_transcript_khong_co_metadata_do_tin_cay_van_tom_tat_duoc(db_session, khong_dung_hang_doi):
    """Đoạn có `confidence=None` (job cũ / đường fallback) từng trả 409 `stt_confidence_unavailable`.

    Không còn: không đo được độ tin cậy thì cũng không được lấy đó làm lý do chặn.
    """
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    db_session.add(
        TranscriptSegment(
            job_id=job.id, start_ms=0, end_ms=900, text_raw="đoạn", confidence=None
        )
    )
    db_session.flush()
    db_session.commit()

    voice_endpoint.start_summarize(db_session, user, job.id)

    assert len(khong_dung_hang_doi) == 1


def test_khong_co_canh_bao_thi_tom_tat_van_chay_binh_thuong(db_session, khong_dung_hang_doi):
    """§19.5 — bỏ cổng chặn không được làm hỏng luồng vốn đã chạy tốt."""
    user = _user(db_session)
    job = _job(db_session, user, for_contract=False)
    db_session.add(
        TranscriptSegment(
            job_id=job.id, start_ms=0, end_ms=900, text_raw="đoạn rõ", confidence=0.95
        )
    )
    db_session.flush()
    db_session.commit()

    voice_endpoint.start_summarize(db_session, user, job.id)

    assert len(khong_dung_hang_doi) == 1


def test_van_chan_khi_chua_co_transcript(db_session, khong_dung_hang_doi):
    """Lý do kỹ thuật THẬT vẫn phải chặn: không có transcript thì không có gì để tóm."""
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    db_session.commit()

    with pytest.raises(BadRequestError):
        voice_endpoint.start_summarize(db_session, user, job.id)

    assert khong_dung_hang_doi == []


def test_khong_chay_tom_tat_hai_lan_khi_dang_xu_ly(db_session, khong_dung_hang_doi):
    """§19.14 — job đang PROCESSING thì không được xếp hàng thêm lần nữa."""
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True, status=AudioJobStatus.PROCESSING)
    _doan_nghe_khong_ro(db_session, job, 1)
    db_session.commit()

    with pytest.raises(BadRequestError):
        voice_endpoint.start_summarize(db_session, user, job.id)

    assert khong_dung_hang_doi == []


def test_ban_ghi_cu_giu_nguyen_co_for_contract_khong_gay_loi(db_session, khong_dung_hang_doi):
    """§19.13 — bản ghi cũ vẫn còn `for_contract=True` trong DB (không có migration xoá cột).

    Cột phải trở nên VÔ HẠI: đọc ra bình thường, không còn tác dụng gác cửa.
    """
    user = _user(db_session)
    job = _job(db_session, user, for_contract=True)
    job.stt_confidence_bypassed = False
    _doan_nghe_khong_ro(db_session, job, 3)
    db_session.commit()

    resp = voice_endpoint.voice_service.get_job(db_session, user.id, job.id)
    assert resp.for_contract is True          # giá trị cũ đọc được, không vỡ

    voice_endpoint.start_summarize(db_session, user, job.id)
    assert len(khong_dung_hang_doi) == 1      # nhưng không còn chặn gì


def test_khong_con_lay_do_tin_cay_lam_dieu_kien_chan(db_session):
    """Khoá lại ở mức mã nguồn: endpoint summarize không được đọc lại các tín hiệu HITL.

    Test hành vi ở trên có thể xanh nhầm nếu ai đó thêm cổng chặn dưới một điều kiện khác
    (ví dụ chỉ chặn khi số đoạn > 10). Kiểm tra thẳng thân hàm để chặn cả loại đó.
    """
    import inspect

    # Bỏ comment trước khi soi: chính các comment giải thích "vì sao KHÔNG còn chặn" cũng
    # chứa những tên này, và chúng vô hại.
    ma_nguon = "\n".join(
        dong for dong in inspect.getsource(voice_endpoint.start_summarize).splitlines()
        if not dong.strip().startswith("#")
    )
    for dau_hieu in ("for_contract", "thong_ke_do_tin_cay", "stt_confidence_bypassed", "needs_review"):
        assert dau_hieu not in ma_nguon, (
            f"`{dau_hieu}` xuất hiện lại trong start_summarize — cổng chặn theo độ tin cậy đã bị dựng lại"
        )
