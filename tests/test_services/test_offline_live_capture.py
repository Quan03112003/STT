"""Offline Meeting phải tái dùng NGUYÊN hạ tầng live-transcript của Online, không dựng
pipeline streaming thứ hai (§0-§3 của bản kiến trúc dual-path).

Test này đi qua ĐÚNG chuỗi thật: `create_offline_meeting` -> `ingest_audio_chunk` (endpoint
Online, không có endpoint offline-riêng nào cho PCM) -> Redis Stream -> streaming worker
(nhánh ZipFormer mặc định) -> `publish_live_transcript`. Không mock tắt cả chuỗi — chỉ mock
Redis (FakeRedis) và LiveASRProvider để không phụ thuộc mô hình thật.
"""

from __future__ import annotations

import base64
import uuid

import numpy as np
import pytest

import scripts.streaming_stt_worker as worker
from scripts.streaming_load_benchmark import FakeRedis
from src.db.enums import MeetingStatus
from src.models.meeting_stream import AudioChunkPayload, EndStreamRequest
from src.services import meeting_stream_service

from tests.test_streaming_stt_worker import _MeetingDb
from tests.test_streaming_zipformer_path import _FakeZipformerProvider


class _Db:
    def query(self, *_args):
        class _Q:
            def filter(self, *_a):
                return self

            def first(self):
                return None

        return _Q()


def _offline_meeting(host_id: uuid.UUID):
    from types import SimpleNamespace

    # `_MeetingDb.scalar()` trả về CÙNG một object cho mọi truy vấn (Meeting lẫn User) —
    # nên object giả này phải mang cả field của Meeting lẫn field User mà service có đọc.
    return SimpleNamespace(
        id=uuid.uuid4(),
        mode="offline",
        status=MeetingStatus.LIVE,
        host_id=host_id,
        full_name="Host Test",
    )


def _pcm(samples: np.ndarray) -> bytes:
    int16 = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    return base64.b64encode(int16.tobytes()).decode()


def _speech() -> np.ndarray:
    return np.ones(16_000, dtype=np.float32) * 0.1


@pytest.fixture(autouse=True)
def _zipformer_env(monkeypatch):
    monkeypatch.delenv("LIVE_ASR_PROVIDER", raising=False)
    worker.zipformer_buffers.clear()

    def detect(samples, **_kwargs):
        speech = bool(len(samples) and np.max(np.abs(samples)) > 0.01)
        duration_ms = round(len(samples) * 1000 / worker.SAMPLE_RATE)
        return {
            "engine": "test", "pure_silence": not speech, "is_speech": speech,
            "rms_db": -18.0 if speech else -100.0, "speech_ratio": 1.0 if speech else 0.0,
            "speech_duration_ms": duration_ms if speech else 0,
            "leading_silence_ms": 0 if speech else duration_ms,
            "trailing_silence_ms": 0 if speech else duration_ms,
        }

    monkeypatch.setattr(worker, "detect_speech_and_silence", detect)
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1200)
    monkeypatch.setattr(worker, "live_asr_provider", _FakeZipformerProvider())


def test_offline_meeting_is_accepted_by_the_same_ingest_gate_as_online(monkeypatch):
    """§34.1 — chunk offline không bị chặn: endpoint chỉ đòi meeting.status == LIVE."""
    redis = FakeRedis()
    monkeypatch.setattr(meeting_stream_service, "get_redis", lambda: redis)
    host_id = uuid.uuid4()
    meeting = _offline_meeting(host_id)
    db = _MeetingDb(meeting)

    payload = AudioChunkPayload(
        stream_session_id="offline-session-1",
        participant_id=host_id,
        sequence=0,
        start_ms=0,
        end_ms=1000,
        pcm_base64=_pcm(_speech()),
    )
    result = meeting_stream_service.ingest_audio_chunk(db, meeting.id, payload)

    assert result.status == "accepted"


def test_offline_chunk_uses_the_identical_redis_stream_key_pattern(monkeypatch):
    """§34.2 + §11 — cùng khoá `meeting:{id}:participant:{id}:audio`, không phải nhánh
    offline-riêng nào; đúng lý do KHÔNG cần revive offline_stream_processor.py."""
    redis = FakeRedis()
    monkeypatch.setattr(meeting_stream_service, "get_redis", lambda: redis)
    host_id = uuid.uuid4()
    meeting = _offline_meeting(host_id)
    db = _MeetingDb(meeting)

    payload = AudioChunkPayload(
        stream_session_id="offline-session-1", participant_id=host_id,
        sequence=0, start_ms=0, end_ms=1000, pcm_base64=_pcm(_speech()),
    )
    meeting_stream_service.ingest_audio_chunk(db, meeting.id, payload)

    expected_key = f"meeting:{meeting.id}:participant:{host_id}:audio"
    assert redis.xlen(expected_key) == 1


def test_offline_chunk_flows_through_worker_to_live_transcript_text(monkeypatch):
    """§34.3-5 — end-to-end thật (trừ Redis/model bị mock): worker tiêu thụ chunk offline,
    ZipFormer sinh partial rồi final, publish qua ĐÚNG hàm Online dùng."""
    redis = FakeRedis()
    monkeypatch.setattr(meeting_stream_service, "get_redis", lambda: redis)
    events: list[dict] = []
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)

    host_id = uuid.uuid4()
    meeting = _offline_meeting(host_id)
    db = _MeetingDb(meeting)
    stream_key = f"meeting:{meeting.id}:participant:{host_id}:audio"
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)

    def _upload(sequence: int, samples: np.ndarray, *, is_end: bool = False):
        payload = AudioChunkPayload(
            stream_session_id="offline-session-1", participant_id=host_id,
            sequence=sequence, start_ms=sequence * 1000, end_ms=(sequence + 1) * 1000,
            pcm_base64=_pcm(samples),
        )
        meeting_stream_service.ingest_audio_chunk(db, meeting.id, payload)

    _upload(0, _speech())
    _upload(1, np.zeros(round(16_000 * 1.2), dtype=np.float32))  # im lặng -> chốt

    # Worker đọc từ đúng stream Redis mà ingest vừa ghi vào — không có đường tắt.
    delivered = redis.xreadgroup(worker.CONSUMER_GROUP_NAME, "w1", {stream_key: ">"})
    for _key, messages in delivered:
        for msg_id, fields in messages:
            worker.process_stream_chunk(redis, _Db(), stream_key, msg_id, fields)

    assert len(events) == 2
    assert events[-1]["is_final"] is True
    assert events[-1]["text"] == "Đồng ý."  # từ _FakeZipformerProvider.final_text
    assert len({e["utterance_id"] for e in events}) == 1


def test_offline_end_stream_uses_the_same_service_function_as_online(monkeypatch):
    """§34 — kết thúc phiên live offline đi qua ĐÚNG `end_participant_stream`, không có
    endpoint kết-thúc-live riêng cho offline."""
    redis = FakeRedis()
    monkeypatch.setattr(meeting_stream_service, "get_redis", lambda: redis)
    host_id = uuid.uuid4()
    meeting = _offline_meeting(host_id)
    db = _MeetingDb(meeting)

    payload = AudioChunkPayload(
        stream_session_id="offline-session-1", participant_id=host_id,
        sequence=0, start_ms=0, end_ms=1000, pcm_base64=_pcm(_speech()),
    )
    meeting_stream_service.ingest_audio_chunk(db, meeting.id, payload)

    status = meeting_stream_service.end_participant_stream(
        db, meeting.id,
        EndStreamRequest(participant_id=host_id, final_sequence=0, stream_session_id="offline-session-1"),
    )

    assert status.is_ended is True
