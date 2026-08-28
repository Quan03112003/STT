"""`_process_zipformer_chunk` là đường mặc định thật (LIVE_ASR_PROVIDER=zipformer), khác
với `process_stream_chunk`'s local-fallback body mà `tests/test_streaming_stt_worker.py`
kiểm — file đó ép LIVE_ASR_PROVIDER=phowhisper nên chưa từng chạm nhánh này.

Không có test nào ở đây trước khi rà lại: nhánh production thật đã thiếu drop-guard,
utterance_id ngẫu nhiên, publish không có revision. Khoá lại các bất biến §7-13 (đợt sửa
Live Transcript lifecycle trước) TRÊN ĐÚNG nhánh mà production dùng.
"""

from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass

import numpy as np
import pytest

import scripts.streaming_stt_worker as worker
from scripts.streaming_load_benchmark import FakeRedis


class _Query:
    def filter(self, *_args):
        return self

    def first(self):
        return None


class _Db:
    def query(self, *_args):
        return _Query()


@dataclass
class _FakeUpdate:
    text: str
    decode_ms: float = 5.0
    audio_seconds: float = 1.0

    @property
    def rtf(self) -> float:
        return self.decode_ms / 1000.0 / max(self.audio_seconds, 0.001)


class _FakeZipformerProvider:
    """Trả `text_by_stream[stream_id]` khi finalize; partial giữ nguyên đến lúc đó."""

    def __init__(self, final_text: str = "Đồng ý.") -> None:
        self.final_text = final_text
        self.created: list[str] = []
        self.reset_calls: list[str] = []
        self._accepted_seconds: dict[str, float] = {}

    def create_stream(self, stream_id: str) -> None:
        self.created.append(stream_id)
        self._accepted_seconds[stream_id] = 0.0

    def accept_audio(self, stream_id: str, samples: np.ndarray) -> _FakeUpdate:
        self._accepted_seconds[stream_id] = self._accepted_seconds.get(stream_id, 0.0) + len(samples) / worker.SAMPLE_RATE
        return _FakeUpdate(text="", audio_seconds=self._accepted_seconds[stream_id])

    def finalize(self, stream_id: str) -> _FakeUpdate:
        return _FakeUpdate(text=self.final_text, audio_seconds=self._accepted_seconds.get(stream_id, 1.0))

    def reset(self, stream_id: str) -> None:
        self.reset_calls.append(stream_id)


@pytest.fixture
def events(monkeypatch):
    """`publish_live_transcript` tự mở kết nối Redis riêng qua `get_redis()`, không dùng
    `r` được truyền vào worker — mock thẳng hàm publish, đúng cách file test anh em làm."""
    captured: list[dict] = []
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: captured.append(item) or item)
    return captured


@pytest.fixture(autouse=True)
def _zipformer_env(monkeypatch):
    """KHÔNG ép phowhisper — đây chính là điểm khác biệt so với file test kia."""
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
    fake = _FakeZipformerProvider()
    monkeypatch.setattr(worker, "live_asr_provider", fake)
    return fake


def _pcm(samples: np.ndarray) -> bytes:
    int16 = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    return base64.b64encode(int16.tobytes())


def _data(pcm: bytes, sequence: int, *, session: str = "session-A", is_end: bool = False) -> dict[bytes, bytes]:
    return {
        b"pcm_base64": pcm,
        b"sequence": str(sequence).encode(),
        b"start_ms": str(sequence * 1000).encode(),
        b"end_ms": str((sequence + 1) * 1000).encode(),
        b"is_end": b"1" if is_end else b"0",
        b"stream_session_id": session.encode(),
        b"capture_started_at_ms": str(10_000 + sequence * 1000).encode(),
    }


def _speech() -> np.ndarray:
    return np.ones(worker.SAMPLE_RATE, dtype=np.float32) * 0.1


def _silence(seconds: float = 1.2) -> np.ndarray:
    return np.zeros(round(worker.SAMPLE_RATE * seconds), dtype=np.float32)


def _stream_key() -> tuple[str, uuid.UUID, uuid.UUID]:
    meeting_id, participant_id = uuid.uuid4(), uuid.uuid4()
    return f"meeting:{meeting_id}:participant:{participant_id}:audio", meeting_id, participant_id


def _process(redis, meeting_id, participant_id, stream_key, msg_id, data):
    worker.process_stream_chunk(redis, _Db(), stream_key, msg_id, data)


def test_deterministic_utterance_id_used_not_random(events):
    """§8/§13 (đợt trước) — nhánh mặc định KHÔNG còn dùng uuid4 ngẫu nhiên."""
    redis = FakeRedis()
    stream_key, meeting_id, participant_id = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)

    _process(redis, meeting_id, participant_id, stream_key, "1-1", _data(_pcm(_speech()), 0))

    assert len(events) == 1
    expected = worker._deterministic_utterance_id(meeting_id, participant_id, "session-A", 0)
    assert events[0]["utterance_id"] == expected


def test_stale_session_packet_dropped_before_touching_decoder(events):
    """§9 — gói trễ từ phiên đã nghỉ hưu không được coi là 'phiên mới' và reset decoder B."""
    redis = FakeRedis()
    stream_key, meeting_id, participant_id = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)

    # Phiên A bắt đầu nói.
    _process(redis, meeting_id, participant_id, stream_key, "1-1", _data(_pcm(_speech()), 0, session="session-A"))
    # Phiên B bắt đầu (mute/unmute) — ingest thật sẽ ghi meta.stream_session_id=session-B
    # trước khi chunk đến worker; mô phỏng lại đúng field đó.
    meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
    # `ingest_audio_chunk` thật đặt lại last_processed_sequence=-1 khi đổi phiên (xem
    # meeting_stream_service.py, khối `if is_new_session:`) — mô phỏng đúng chỗ đó, nếu
    # không sequence=0 của phiên B sẽ bị hiểu nhầm là "đã xử lý" (còn sót từ phiên A).
    redis.hset(meta_key, "stream_session_id", "session-B")
    redis.hset(meta_key, "last_processed_sequence", "-1")
    _process(redis, meeting_id, participant_id, stream_key, "1-2", _data(_pcm(_speech()), 0, session="session-B"))

    fake_provider = worker.live_asr_provider
    reset_before = list(fake_provider.reset_calls)

    # Gói TRỄ từ phiên A đến sau — phải bị loại, KHÔNG được coi là phiên mới thứ ba.
    _process(redis, meeting_id, participant_id, stream_key, "1-3", _data(_pcm(_speech()), 1, session="session-A"))

    assert fake_provider.reset_calls == reset_before, "decoder của phiên B không được reset bởi gói trễ của phiên A"
    assert {e["stream_session_id"] for e in events} == {"session-A", "session-B"}


def test_replayed_end_marker_is_idempotent(events):
    """END bị Redis giao lại lần hai (khởi động lại worker) không tạo FINAL trùng."""
    redis = FakeRedis()
    stream_key, meeting_id, participant_id = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)

    _process(redis, meeting_id, participant_id, stream_key, "1-1", _data(_pcm(_speech()), 0))
    _process(redis, meeting_id, participant_id, stream_key, "1-2", _data(b"", 1, is_end=True))
    finals_first = len([e for e in events if e["is_final"]])

    _process(redis, meeting_id, participant_id, stream_key, "1-3", _data(b"", 1, is_end=True))

    assert finals_first == 1
    assert len([e for e in events if e["is_final"]]) == 1


def test_revision_increments_across_partial_and_final(events):
    redis = FakeRedis()
    stream_key, meeting_id, participant_id = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)

    _process(redis, meeting_id, participant_id, stream_key, "1-1", _data(_pcm(_speech()), 0))
    _process(redis, meeting_id, participant_id, stream_key, "1-2", _data(_pcm(_silence()), 1))

    revisions = [e["revision"] for e in events]
    assert revisions == sorted(revisions)
    assert revisions[-1] > revisions[0]
    assert events[-1]["is_final"] is True
