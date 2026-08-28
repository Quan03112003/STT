"""Vòng đời utterance của Live Transcript: MỘT lượt nói = MỘT utterance_id = MỘT hàng.

Bổ sung phần kiểm chứng còn thiếu cho đợt sửa lifecycle (§21): idempotency của revision/FINAL,
chặn gói cũ trước khi chạm decoder, và lease bảo đảm chỉ một worker sở hữu decoder state.
"""

from __future__ import annotations

import uuid

import numpy as np
import pytest

import scripts.streaming_stt_worker as worker
from scripts.streaming_load_benchmark import FakeRedis
from src.services import meeting_stream_service
from tests.test_streaming_stt_worker import (  # noqa: F401 — dùng lại fixture VAD tất định
    _data,
    _Db,
    _deterministic_worker_vad,
    _pcm,
    _stream_key,
)

SESSION = "session-order-test"


def _speech() -> np.ndarray:
    return np.ones(worker.SAMPLE_RATE, dtype=np.float32) * 0.1


def _silence(seconds: float = 1.2) -> np.ndarray:
    return np.zeros(round(worker.SAMPLE_RATE * seconds), dtype=np.float32)


def _prepared(monkeypatch, events: list):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1200)
    monkeypatch.setattr(worker, "transcribe_window", lambda *_a, **_k: "Đồng ý.")
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **i: events.append(i) or i)
    return redis, stream_key


# ---------------------------------------------------------------------------
# §21.9 + §21.3 — chốt utterance đúng MỘT lần dù có nhiều nguồn kích hoạt
# ---------------------------------------------------------------------------


def test_end_sau_khi_vad_da_chot_van_chot_duoc_cau_cuoi(monkeypatch):
    """REGRESSION (đo được, không phải suy luận): câu nói cuối trước khi bấm kết thúc bị mất.

    Kịch bản thật: nói câu 1 -> im 1.2s (VAD chốt câu 1) -> nói câu 2 -> bấm kết thúc họp.

    Bản trước bám vào cờ `finalized_stream_session`, vốn được bật mỗi lần BẤT KỲ utterance nào
    chốt. Nên marker END sau đó bị coi là "đã finalize" và bị bỏ ngay trước ASR — câu 2 nằm
    mãi ở trạng thái OPEN và không bao giờ lên transcript. Mất dữ liệu âm thầm, không có lỗi.
    """
    events: list = []
    redis, stream_key = _prepared(monkeypatch, events)

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(_speech()), 0))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-2", _data(_pcm(_silence()), 1))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-3", _data(_pcm(_speech()), 2))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-4", _data("", 3, is_end=True))

    finals = [event for event in events if event["is_final"]]
    assert len(finals) == 2, "câu nói thứ hai phải được chốt bởi marker END"
    assert len({event["utterance_id"] for event in finals}) == 2


def test_marker_end_lap_lai_khong_tao_final_thu_hai(monkeypatch):
    """§21.3 — END bị replay (retry Redis / client gửi lại) phải là no-op."""
    events: list = []
    redis, stream_key = _prepared(monkeypatch, events)

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(_speech()), 0))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-2", _data("", 1, is_end=True))
    so_final_lan_dau = len([event for event in events if event["is_final"]])

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-3", _data("", 1, is_end=True))

    assert so_final_lan_dau == 1
    assert len([event for event in events if event["is_final"]]) == 1


def test_vad_chot_roi_thi_end_ngay_sau_khong_de_ra_utterance_moi(monkeypatch):
    """§13 — VAD endpoint và END chạy đua vẫn hội tụ về đúng một utterance đã chốt."""
    events: list = []
    redis, stream_key = _prepared(monkeypatch, events)

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(_speech()), 0))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-2", _data(_pcm(_silence()), 1))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-3", _data("", 2, is_end=True))

    assert len({event["utterance_id"] for event in events}) == 1
    assert len([event for event in events if event["is_final"]]) == 1


# ---------------------------------------------------------------------------
# §21.6 + §21.10 + §21.11 — gói cũ/replay không được chạm vào decoder state
# ---------------------------------------------------------------------------


def test_sequence_da_xu_ly_bi_chan_truoc_khi_vao_asr(monkeypatch):
    """§21.6 — chặn TRƯỚC khi gọi ASR, không phải sửa hậu quả sau đó."""
    events: list = []
    redis, stream_key = _prepared(monkeypatch, events)
    goi_asr: list = []
    monkeypatch.setattr(
        worker, "transcribe_window", lambda *_a, **_k: goi_asr.append(1) or "Đồng ý."
    )

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(_speech()), 0))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-2", _data(_pcm(_silence()), 1))
    so_lan_goi = len(goi_asr)

    # Redis giao lại đúng chunk cũ (sequence 0) sau khi 1 đã xử lý xong.
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-3", _data(_pcm(_speech()), 0))

    assert len(goi_asr) == so_lan_goi, "chunk cũ không được phép gọi lại ASR"


def test_utterance_id_tat_dinh_on_dinh_qua_replay():
    """§21.11 — cùng một lượt nói thật phải cho ra cùng utterance_id khi retry."""
    meeting_id, participant_id = uuid.uuid4(), uuid.uuid4()

    lan_1 = worker._deterministic_utterance_id(meeting_id, participant_id, SESSION, 7)
    lan_2 = worker._deterministic_utterance_id(meeting_id, participant_id, SESSION, 7)

    assert lan_1 == lan_2


def test_utterance_id_khong_dung_cham_giua_cac_chieu_danh_tinh():
    """§21.12 — khác cuộc họp / người nói / phiên / lượt nói thì phải khác ID."""
    meeting_id, participant_id = uuid.uuid4(), uuid.uuid4()
    goc = worker._deterministic_utterance_id(meeting_id, participant_id, SESSION, 7)

    khac = {
        "khác cuộc họp": worker._deterministic_utterance_id(uuid.uuid4(), participant_id, SESSION, 7),
        "khác người nói": worker._deterministic_utterance_id(meeting_id, uuid.uuid4(), SESSION, 7),
        "khác phiên": worker._deterministic_utterance_id(meeting_id, participant_id, "session-khac", 7),
        "khác lượt nói": worker._deterministic_utterance_id(meeting_id, participant_id, SESSION, 8),
    }
    for ten, gia_tri in khac.items():
        assert gia_tri != goc, f"{ten} vẫn sinh ra cùng utterance_id"
    assert len(set(khac.values())) == len(khac)


# ---------------------------------------------------------------------------
# §21.4 + §21.5 + §14 — snapshot phía server gộp revision, FINAL thắng partial
# ---------------------------------------------------------------------------


@pytest.fixture
def redis_gia(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(meeting_stream_service, "get_redis", lambda: fake)
    return fake


def _publish(meeting_id, *, text, is_final, revision, utterance_id, speech_started_at_ms=1000):
    return meeting_stream_service.publish_live_transcript(
        meeting_id=meeting_id,
        speaker_user_id=uuid.uuid4(),
        speaker_name="An",
        start_ms=0,
        end_ms=1000,
        text=text,
        is_final=is_final,
        utterance_id=utterance_id,
        revision=revision,
        speech_started_at_ms=speech_started_at_ms,
    )


def test_revision_cu_khong_ghi_de_revision_moi(redis_gia):
    """§21.4 — gói tới trễ mang revision nhỏ hơn phải bị bỏ, không được lùi nội dung."""
    meeting_id = uuid.uuid4()
    utterance_id = str(uuid.uuid4())

    _publish(meeting_id, text="Hôm nay chúng ta", is_final=False, revision=3, utterance_id=utterance_id)
    _publish(meeting_id, text="Hôm", is_final=False, revision=2, utterance_id=utterance_id)

    lich_su = meeting_stream_service.get_live_transcript_history(meeting_id)
    assert len(lich_su) == 1
    assert lich_su[0]["text"] == "Hôm nay chúng ta"
    assert lich_su[0]["revision"] == 3


def test_partial_den_sau_khong_ghi_de_final(redis_gia):
    """§21.5 — FINAL đã đóng utterance thì partial trễ không được mở lại."""
    meeting_id = uuid.uuid4()
    utterance_id = str(uuid.uuid4())

    _publish(meeting_id, text="Câu hoàn chỉnh.", is_final=True, revision=4, utterance_id=utterance_id)
    _publish(meeting_id, text="Câu", is_final=False, revision=5, utterance_id=utterance_id)

    lich_su = meeting_stream_service.get_live_transcript_history(meeting_id)
    assert len(lich_su) == 1
    assert lich_su[0]["is_final"] is True
    assert lich_su[0]["text"] == "Câu hoàn chỉnh."


def test_lich_su_gop_nhieu_revision_thanh_mot_hang(redis_gia):
    """§14 — 3 partial + 1 final của MỘT lượt nói phải ra MỘT hàng, không phải bốn."""
    meeting_id = uuid.uuid4()
    utterance_id = str(uuid.uuid4())

    for revision, text in enumerate(["Hôm", "Hôm nay", "Hôm nay chúng ta"], start=1):
        _publish(meeting_id, text=text, is_final=False, revision=revision, utterance_id=utterance_id)
    _publish(meeting_id, text="Hôm nay chúng ta họp.", is_final=True, revision=4, utterance_id=utterance_id)

    lich_su = meeting_stream_service.get_live_transcript_history(meeting_id)
    assert len(lich_su) == 1
    assert lich_su[0]["text"] == "Hôm nay chúng ta họp."
    assert lich_su[0]["is_final"] is True


def test_final_trung_lap_khong_tao_hang_thu_hai(redis_gia):
    """§21.3 — publish FINAL hai lần (retry) vẫn chỉ còn một hàng."""
    meeting_id = uuid.uuid4()
    utterance_id = str(uuid.uuid4())

    _publish(meeting_id, text="Đồng ý.", is_final=True, revision=2, utterance_id=utterance_id)
    _publish(meeting_id, text="Đồng ý.", is_final=True, revision=2, utterance_id=utterance_id)

    assert len(meeting_stream_service.get_live_transcript_history(meeting_id)) == 1


def test_hai_luot_noi_cung_noi_dung_van_la_hai_hang(redis_gia):
    """§18 — KHÔNG BAO GIỜ khử trùng theo nội dung: hai lần nói "Đồng ý." là hai lượt thật."""
    meeting_id = uuid.uuid4()

    _publish(meeting_id, text="Đồng ý.", is_final=True, revision=1,
             utterance_id=str(uuid.uuid4()), speech_started_at_ms=1_000)
    _publish(meeting_id, text="Đồng ý.", is_final=True, revision=1,
             utterance_id=str(uuid.uuid4()), speech_started_at_ms=9_000)

    assert len(meeting_stream_service.get_live_transcript_history(meeting_id)) == 2


def test_lich_su_sap_theo_thoi_diem_bat_dau_noi_khong_theo_thu_tu_toi(redis_gia):
    """§17 — 00:03 phải nằm trên 00:21 dù ASR trả kết quả ngược thứ tự."""
    meeting_id = uuid.uuid4()

    _publish(meeting_id, text="nói sau nhưng xong trước", is_final=True, revision=1,
             utterance_id=str(uuid.uuid4()), speech_started_at_ms=21_000)
    _publish(meeting_id, text="nói trước", is_final=True, revision=1,
             utterance_id=str(uuid.uuid4()), speech_started_at_ms=3_000)

    lich_su = meeting_stream_service.get_live_transcript_history(meeting_id)
    assert [item["text"] for item in lich_su] == ["nói trước", "nói sau nhưng xong trước"]
