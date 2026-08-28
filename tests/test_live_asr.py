from __future__ import annotations

import base64
import uuid

import numpy as np

import scripts.streaming_stt_worker as worker
from scripts.streaming_load_benchmark import FakeRedis
from src.services.live_asr import LiveASRUpdate, is_obvious_streaming_garbage


class _Query:
    def filter(self, *_args):
        return self

    def first(self):
        return None


class _Db:
    def query(self, *_args):
        return _Query()


class FakeStreamingProvider:
    name = "zipformer"

    def __init__(self):
        self.audio: dict[str, float] = {}
        self.closed: list[str] = []

    def create_stream(self, stream_id: str) -> None:
        self.audio.setdefault(stream_id, 0.0)

    def accept_audio(self, stream_id: str, samples: np.ndarray) -> LiveASRUpdate:
        self.create_stream(stream_id)
        self.audio[stream_id] += len(samples) / worker.SAMPLE_RATE
        seconds = self.audio[stream_id]
        return LiveASRUpdate(f"Câu {stream_id[-4:]}", 10.0, seconds)

    def get_partial(self, stream_id: str) -> str:
        return f"Câu {stream_id[-4:]}"

    def finalize(self, stream_id: str) -> LiveASRUpdate:
        seconds = self.audio.pop(stream_id, 0.0)
        self.closed.append(stream_id)
        return LiveASRUpdate("Đồng ý", 8.0, seconds)

    def reset(self, stream_id: str) -> None:
        self.audio.pop(stream_id, None)

    def close(self) -> None:
        self.audio.clear()


def _pcm(samples: np.ndarray) -> str:
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    return base64.b64encode(pcm.tobytes()).decode()


def _data(sequence: int, samples: np.ndarray, *, session: str, is_end: bool = False):
    return {
        b"pcm_base64": _pcm(samples).encode(),
        b"sequence": str(sequence).encode(),
        b"start_ms": str(sequence * 500).encode(),
        b"end_ms": str((sequence + 1) * 500).encode(),
        b"is_end": b"1" if is_end else b"0",
        b"stream_session_id": session.encode(),
        b"capture_started_at_ms": str(10_000 + sequence * 500).encode(),
    }


def _vad(samples: np.ndarray, **_kwargs):
    speech = bool(len(samples) and np.max(np.abs(samples)) > 0.01)
    duration = round(len(samples) * 1000 / worker.SAMPLE_RATE)
    return {
        "engine": "test",
        "pure_silence": not speech,
        "is_speech": speech,
        "rms_db": -18.0 if speech else -100.0,
        "speech_ratio": 1.0 if speech else 0.0,
        "speech_duration_ms": duration if speech else 0,
        "leading_silence_ms": 0 if speech else duration,
        "trailing_silence_ms": 0 if speech else duration,
    }


def _key(meeting_id: uuid.UUID, participant_id: uuid.UUID) -> str:
    return f"meeting:{meeting_id}:participant:{participant_id}:audio"


def test_zipformer_state_is_independent_per_participant_and_session(monkeypatch):
    redis = FakeRedis()
    provider = FakeStreamingProvider()
    events = []
    meeting = uuid.uuid4()
    users = [uuid.uuid4(), uuid.uuid4()]
    keys = [_key(meeting, user) for user in users]
    for key in keys:
        redis.xgroup_create(key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    monkeypatch.setenv("LIVE_ASR_PROVIDER", "zipformer")
    monkeypatch.setattr(worker, "live_asr_provider", provider)
    monkeypatch.setattr(worker, "detect_speech_and_silence", _vad)
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    worker.zipformer_buffers.clear()
    speech = np.ones(8000, np.float32) * 0.1

    worker.process_stream_chunk(redis, _Db(), keys[0], "1-1", _data(0, speech, session="hung"))
    worker.process_stream_chunk(redis, _Db(), keys[1], "2-1", _data(0, speech, session="quan"))

    decoder_ids = {state["decoder_id"] for state in worker.zipformer_buffers.values()}
    assert len(decoder_ids) == 2
    assert any(decoder.endswith(":hung") for decoder in decoder_ids)
    assert any(decoder.endswith(":quan") for decoder in decoder_ids)
    assert {event["speaker_user_id"] for event in events} == set(users)
    assert {event["speaker_name"] for event in events} == {"Participant"}


def test_zipformer_1200ms_endpoint_and_short_final_use_same_bubble(monkeypatch):
    redis = FakeRedis()
    provider = FakeStreamingProvider()
    events = []
    meeting, user = uuid.uuid4(), uuid.uuid4()
    key = _key(meeting, user)
    redis.xgroup_create(key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    monkeypatch.setenv("LIVE_ASR_PROVIDER", "zipformer")
    monkeypatch.setattr(worker, "live_asr_provider", provider)
    monkeypatch.setattr(worker, "detect_speech_and_silence", _vad)
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1200)
    monkeypatch.setenv("LIVE_PARTIAL_PUBLISH_MS", "0")
    worker.zipformer_buffers.clear()
    speech = np.ones(8000, np.float32) * 0.1
    silence = np.zeros(8000, np.float32)

    worker.process_stream_chunk(redis, _Db(), key, "1-1", _data(0, speech, session="one"))
    worker.process_stream_chunk(redis, _Db(), key, "1-2", _data(1, silence, session="one"))
    worker.process_stream_chunk(redis, _Db(), key, "1-3", _data(2, silence, session="one"))
    assert key in worker.zipformer_buffers
    worker.process_stream_chunk(redis, _Db(), key, "1-4", _data(3, silence, session="one"))

    assert key not in worker.zipformer_buffers
    visible = [event for event in events if event["display_state"] != "recognizing"]
    assert visible[-1]["display_state"] == "final"
    assert visible[-1]["text"] == "Đồng ý"
    assert len({event["utterance_id"] for event in events}) == 1


def test_zipformer_reconnect_resets_old_decoder(monkeypatch):
    redis = FakeRedis()
    provider = FakeStreamingProvider()
    meeting, user = uuid.uuid4(), uuid.uuid4()
    key = _key(meeting, user)
    redis.xgroup_create(key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    monkeypatch.setenv("LIVE_ASR_PROVIDER", "zipformer")
    monkeypatch.setattr(worker, "live_asr_provider", provider)
    monkeypatch.setattr(worker, "detect_speech_and_silence", _vad)
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: item)
    worker.zipformer_buffers.clear()
    speech = np.ones(8000, np.float32) * 0.1

    worker.process_stream_chunk(redis, _Db(), key, "1-1", _data(0, speech, session="old"))
    old_decoder = worker.zipformer_buffers[key]["decoder_id"]
    worker.process_stream_chunk(redis, _Db(), key, "1-2", _data(0, speech, session="new"))

    assert old_decoder not in provider.audio
    assert worker.zipformer_buffers[key]["stream_session_id"] == "new"


def test_obvious_repetition_is_suppressed_but_legitimate_short_text_is_not():
    assert is_obvious_streaming_garbage("họ họ họ họ họ")
    assert not is_obvious_streaming_garbage("Đồng ý")
