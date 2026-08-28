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


class _Query:
    def filter(self, *_args):
        return self

    def first(self):
        return None


class _Db:
    def query(self, *_args):
        return _Query()


@pytest.fixture(autouse=True)
def _deterministic_worker_vad(monkeypatch):
    """State-machine tests do not depend on Silero recognizing synthetic tones."""
    monkeypatch.setenv("LIVE_ASR_PROVIDER", "phowhisper")
    worker.zipformer_buffers.clear()
    def detect(samples, **_kwargs):
        duration_ms = round(len(samples) * 1000 / worker.SAMPLE_RATE)
        speech = bool(len(samples) and np.max(np.abs(samples)) > 0.01)
        return {
            "engine": "test",
            "pure_silence": not speech,
            "is_speech": speech,
            "rms_db": -18.0 if speech else -100.0,
            "speech_ratio": 1.0 if speech else 0.0,
            "speech_duration_ms": duration_ms if speech else 0,
            "leading_silence_ms": 0 if speech else duration_ms,
            "trailing_silence_ms": 0 if speech else duration_ms,
        }

    monkeypatch.setattr(worker, "detect_speech_and_silence", detect)


def _pcm(samples: np.ndarray) -> str:
    int16 = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    return base64.b64encode(int16.tobytes()).decode()


def _data(pcm: str, sequence: int, *, is_end: bool = False) -> dict[bytes, bytes]:
    return {
        b"pcm_base64": pcm.encode(),
        b"sequence": str(sequence).encode(),
        b"start_ms": str(sequence * 1000).encode(),
        b"end_ms": str((sequence + 1) * 1000).encode(),
        b"is_end": b"1" if is_end else b"0",
        b"stream_session_id": b"session-order-test",
        b"capture_started_at_ms": str(10_000 + sequence * 1000).encode(),
        b"client_sent_at_ms": str(11_000 + sequence * 1000).encode(),
    }


def _stream_key() -> str:
    return f"meeting:{uuid.uuid4()}:participant:{uuid.uuid4()}:audio"


def test_pure_silence_is_acked_without_stt(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    calls = []
    monkeypatch.setattr(worker, "transcribe_window", lambda *_args, **_kwargs: calls.append(1))

    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-1",
        _data(_pcm(np.zeros(worker.SAMPLE_RATE, dtype=np.float32)), 0),
    )

    assert calls == []
    assert worker.audio_buffers[stream_key]["samples"] == []


def test_partial_updates_same_utterance_then_silence_finalizes(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    monkeypatch.setattr(worker, "transcribe_window", lambda audio, **_kwargs: f"samples-{len(audio)}")
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1000)
    speech = (0.15 * np.sin(np.linspace(0, 400 * np.pi, worker.SAMPLE_RATE))).astype(np.float32)

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(speech), 0))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-2", _data(_pcm(speech), 1))
    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-3",
        _data(_pcm(np.zeros(worker.SAMPLE_RATE, dtype=np.float32)), 2),
    )

    assert len(events) == 2
    assert len({event["utterance_id"] for event in events}) == 1
    assert [event["is_final"] for event in events] == [False, True]
    assert [event["display_state"] for event in events] == ["recognizing", "final"]
    assert {event["stream_session_id"] for event in events} == {"session-order-test"}
    # `utterance_sequence` giờ là bộ đếm LƯỢT NÓI theo từng người (bắt đầu từ 1), không còn
    # là số thứ tự chunk audio — nhờ vậy nó ổn định khi capture session khởi động lại.
    assert {event["utterance_sequence"] for event in events} == {1}
    assert [event["revision"] for event in events] == [1, 2]
    assert {event["utterance_started_at_ms"] for event in events} == {10_000}
    assert worker.audio_buffers[stream_key]["utterance_id"] is None


def test_stable_consecutive_hypotheses_update_one_bubble(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    hypotheses = iter([
        "Hôm nay chúng ta",
        "Hôm nay chúng ta kiểm tra",
        "Hôm nay chúng ta kiểm tra dự án",
        "Hôm nay chúng ta kiểm tra dự án.",
    ])
    monkeypatch.setattr(worker, "MIN_PARTIAL_SPEECH_CONTEXT_SECONDS", 0.0)
    monkeypatch.setattr(worker, "PARTIAL_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1000)
    monkeypatch.setattr(worker, "transcribe_window", lambda *_args, **_kwargs: next(hypotheses))
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    speech = (0.15 * np.sin(np.linspace(0, 400 * np.pi, worker.SAMPLE_RATE))).astype(np.float32)

    for sequence in range(3):
        worker.process_stream_chunk(
            redis,
            _Db(),
            stream_key,
            f"1-{sequence + 1}",
            _data(_pcm(speech), sequence),
        )
    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-4",
        _data(_pcm(np.zeros(worker.SAMPLE_RATE, dtype=np.float32)), 3),
    )

    assert [event["display_state"] for event in events] == [
        "recognizing",
        "stable_partial",
        "stable_partial",
        "final",
    ]
    assert len({event["utterance_id"] for event in events}) == 1
    assert events[-1]["text"] == "Hôm nay chúng ta kiểm tra dự án."


def test_repetitive_garbage_stays_hidden_until_final(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    hypotheses = iter([
        "họ họ họ họ họ",
        "họ họ họ họ họ họ",
        "Dự án hiện vẫn còn một số vấn đề tồn đọng.",
    ])
    monkeypatch.setattr(worker, "MIN_PARTIAL_SPEECH_CONTEXT_SECONDS", 0.0)
    monkeypatch.setattr(worker, "PARTIAL_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1000)
    monkeypatch.setattr(worker, "transcribe_window", lambda *_args, **_kwargs: next(hypotheses))
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    speech = (0.15 * np.sin(np.linspace(0, 400 * np.pi, worker.SAMPLE_RATE))).astype(np.float32)

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(speech), 0))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-2", _data(_pcm(speech), 1))
    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-3",
        _data(_pcm(np.zeros(worker.SAMPLE_RATE, dtype=np.float32)), 2),
    )

    assert [event["display_state"] for event in events] == ["recognizing", "final"]
    assert events[-1]["text"].endswith("tồn đọng.")


def test_quality_scheduler_calls_at_5_7_9_and_caps_partial_context(monkeypatch, caplog):
    caplog.set_level("INFO", logger="streaming_stt_worker")
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    input_durations = []
    clock = [0.0]

    def monotonic():
        clock[0] += 3.0
        return clock[0]

    def transcribe(audio, **_kwargs):
        input_durations.append(len(audio) / worker.SAMPLE_RATE)
        return "Hôm nay chúng ta kiểm tra hệ thống streaming"

    monkeypatch.setattr(worker, "MIN_PARTIAL_SPEECH_CONTEXT_SECONDS", 5.0)
    monkeypatch.setattr(worker, "PARTIAL_INTERVAL_SECONDS", 2.0)
    monkeypatch.setattr(worker, "MAX_PARTIAL_CONTEXT_SECONDS", 8.0)
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1000)
    monkeypatch.setattr(worker.time, "monotonic", monotonic)
    monkeypatch.setattr(worker, "transcribe_window", transcribe)
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    monkeypatch.setattr(
        worker,
        "detect_speech_and_silence",
        lambda *_args, **_kwargs: {
            "pure_silence": False,
            "rms_db": -18.0,
            "speech_ratio": 1.0,
            "speech_duration_ms": 1000,
            "trailing_silence_ms": 0,
        },
    )
    speech = np.ones(worker.SAMPLE_RATE, dtype=np.float32) * 0.1

    for sequence in range(10):
        worker.process_stream_chunk(
            redis,
            _Db(),
            stream_key,
            f"1-{sequence + 1}",
            _data(_pcm(speech), sequence),
        )
        if sequence < 4:
            assert input_durations == []

    monkeypatch.setattr(
        worker,
        "detect_speech_and_silence",
        lambda *_args, **_kwargs: {
            "pure_silence": True,
            "rms_db": -80.0,
            "speech_ratio": 0.0,
            "speech_duration_ms": 0,
            "trailing_silence_ms": 1000,
        },
    )
    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-11",
        _data(_pcm(np.zeros(worker.SAMPLE_RATE, dtype=np.float32)), 10),
    )

    assert input_durations == [5.0, 7.0, 8.0, 10.2]
    assert [event["display_state"] for event in events] == [
        "recognizing",
        "stable_partial",
        "stable_partial",
        "final",
    ]
    metric = next(
        record.message
        for record in caplog.records
        if record.message.startswith("stream_utterance_metrics=")
    )
    assert '"modal_calls_per_utterance":4' in metric
    assert '"total_audio_seconds_processed_by_phowhisper":30.2' in metric
    assert '"stt_reprocess_ratio":3.02' in metric


def test_short_utterance_finalizes_without_waiting_five_seconds(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    input_durations = []
    monkeypatch.setattr(worker, "MIN_PARTIAL_SPEECH_CONTEXT_SECONDS", 5.0)
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1000)
    monkeypatch.setattr(
        worker,
        "transcribe_window",
        lambda audio, **_kwargs: input_durations.append(
            len(audio) / worker.SAMPLE_RATE
        ) or "Đồng ý.",
    )
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    speech = (0.15 * np.sin(np.linspace(0, 400 * np.pi, worker.SAMPLE_RATE))).astype(np.float32)

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(speech), 0))
    assert input_durations == []
    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-2",
        _data(_pcm(np.zeros(worker.SAMPLE_RATE, dtype=np.float32)), 1),
    )

    assert input_durations == [1.2]
    assert [event["display_state"] for event in events] == ["recognizing", "final"]
    assert events[-1]["text"] == "Đồng ý."


def test_one_second_thinking_pause_does_not_finalize(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1200)
    monkeypatch.setattr(worker, "MIN_PARTIAL_SPEECH_CONTEXT_SECONDS", 999.0)
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    speech = np.ones(worker.SAMPLE_RATE, dtype=np.float32) * 0.1

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(speech), 0))
    utterance_id = events[0]["utterance_id"]
    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-2",
        _data(_pcm(np.zeros(worker.SAMPLE_RATE, dtype=np.float32)), 1),
    )
    assert worker.audio_buffers[stream_key]["utterance_id"] == utterance_id
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-3", _data(_pcm(speech), 2))
    assert worker.audio_buffers[stream_key]["utterance_id"] == utterance_id
    assert [event["display_state"] for event in events] == ["recognizing"]


def test_twelve_hundred_ms_silence_finalizes(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    monkeypatch.setattr(worker, "END_SILENCE_MS", 1200)
    monkeypatch.setattr(worker, "transcribe_window", lambda *_args, **_kwargs: "Đồng ý.")
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    speech = np.ones(worker.SAMPLE_RATE, dtype=np.float32) * 0.1
    silence = np.zeros(round(worker.SAMPLE_RATE * 1.2), dtype=np.float32)

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-1", _data(_pcm(speech), 0))
    worker.process_stream_chunk(redis, _Db(), stream_key, "1-2", _data(_pcm(silence), 1))

    assert [event["display_state"] for event in events] == ["recognizing", "final"]
    assert worker.audio_buffers[stream_key]["utterance_id"] is None


def test_ten_second_continuous_speech_remains_one_utterance(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    monkeypatch.setattr(worker, "MAX_UTTERANCE_SECONDS", 0.0)
    monkeypatch.setattr(worker, "MIN_PARTIAL_SPEECH_CONTEXT_SECONDS", 999.0)
    monkeypatch.setattr(worker, "transcribe_window", lambda *_args, **_kwargs: "Một câu dài.")
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    speech = np.ones(worker.SAMPLE_RATE, dtype=np.float32) * 0.1

    for sequence in range(10):
        worker.process_stream_chunk(
            redis,
            _Db(),
            stream_key,
            f"1-{sequence + 1}",
            _data(_pcm(speech), sequence),
        )
    worker.process_stream_chunk(
        redis, _Db(), stream_key, "1-11", _data("", 10, is_end=True)
    )

    assert [event["display_state"] for event in events] == ["recognizing", "final"]
    assert len({event["utterance_id"] for event in events}) == 1


def test_noise_only_chunk_does_not_publish_or_call_stt(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    calls = []
    monkeypatch.setattr(
        worker,
        "detect_speech_and_silence",
        lambda samples, **_kwargs: {
            "engine": "silero",
            "pure_silence": True,
            "is_speech": False,
            "rms_db": -25.0,
            "speech_ratio": 0.0,
            "speech_duration_ms": 0,
            "leading_silence_ms": 1000,
            "trailing_silence_ms": 1000,
        },
    )
    monkeypatch.setattr(worker, "transcribe_window", lambda *_args, **_kwargs: calls.append(1))
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    keyboard_like_noise = np.random.default_rng(4).normal(0, 0.08, worker.SAMPLE_RATE)

    worker.process_stream_chunk(
        redis,
        _Db(),
        stream_key,
        "1-1",
        _data(_pcm(keyboard_like_noise.astype(np.float32)), 0),
    )

    assert calls == []
    assert events == []


def test_modal_empty_is_not_a_primary_error_fallback(monkeypatch):
    import src.config as config
    import src.services.transcription as transcription

    monkeypatch.setattr(config, "get_settings", lambda: type("S", (), {"stt_backend": "modal"})())
    monkeypatch.setattr(worker, "_transcribe_modal", lambda _audio: "")
    monkeypatch.setattr(
        transcription,
        "transcribe_array",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("local fallback called")),
    )

    assert worker.transcribe_window(np.ones(1600, dtype=np.float32), 0.0).text == ""


def test_modal_error_uses_local_fallback(monkeypatch):
    import src.config as config
    import src.services.transcription as transcription

    monkeypatch.setattr(config, "get_settings", lambda: type("S", (), {"stt_backend": "modal"})())
    monkeypatch.setattr(worker, "_transcribe_modal", lambda _audio: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(transcription, "transcribe_array", lambda *_args, **_kwargs: {"text": "fallback"})

    assert worker.transcribe_window(np.ones(1600, dtype=np.float32), 0.0).text == "fallback"


def test_modal_warm_uses_health_method_not_silence_transcription(monkeypatch):
    calls = []

    class Remote:
        @staticmethod
        def remote():
            calls.append("warm")
            return {"ready": True}

    class ModalWorker:
        warm = Remote()

    class ModalClass:
        def __call__(self):
            return ModalWorker()

    import modal
    import src.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: type(
            "S",
            (),
            {
                "modal_app_name": "app",
                "modal_class_name": "PhoWhisperGPU",
                "modal_environment": "main",
            },
        )(),
    )
    monkeypatch.setattr(modal.Cls, "from_name", lambda *_args, **_kwargs: ModalClass())
    monkeypatch.setattr(
        worker,
        "_transcribe_modal",
        lambda *_args: (_ for _ in ()).throw(AssertionError("silence inference called")),
    )

    assert worker._warm_modal() == {"ready": True}
    assert calls == ["warm"]


def test_fake_redis_reclaims_pending_from_dead_worker():
    redis = FakeRedis()
    redis.xadd("stream", {"sequence": "0"})
    redis.xgroup_create("stream", "group", mkstream=True)
    redis.xreadgroup("group", "dead-worker", {"stream": ">"})

    _cursor, claimed, _deleted = redis.xautoclaim(
        "stream", "group", "new-worker", 30_000, "0-0", count=10
    )

    assert len(claimed) == 1
    assert redis.xpending("stream", "group") == 1


class _MeetingDb:
    def __init__(self, meeting, user=None):
        self.meeting = meeting
        self.user = user

    def scalar(self, _query):
        return self.user or self.meeting


def test_new_capture_session_resets_sequence_and_stale_end_is_ignored(monkeypatch):
    redis = FakeRedis()
    meeting_id = uuid.uuid4()
    participant_id = uuid.uuid4()
    meeting = type("MeetingStub", (), {"status": MeetingStatus.LIVE, "full_name": "QA"})()
    db = _MeetingDb(meeting)
    monkeypatch.setattr(meeting_stream_service, "get_redis", lambda: redis)
    pcm = _pcm(np.ones(1600, dtype=np.float32) * 0.1)

    first = AudioChunkPayload(
        stream_session_id="session-old",
        participant_id=participant_id,
        sequence=4,
        start_ms=0,
        end_ms=100,
        pcm_base64=pcm,
    )
    restarted = first.model_copy(update={"stream_session_id": "session-new", "sequence": 0})
    assert meeting_stream_service.ingest_audio_chunk(db, meeting_id, first).status == "accepted"
    assert meeting_stream_service.ingest_audio_chunk(db, meeting_id, restarted).status == "accepted"

    stale = EndStreamRequest(
        participant_id=participant_id,
        final_sequence=4,
        stream_session_id="session-old",
    )
    status = meeting_stream_service.end_participant_stream(db, meeting_id, stale)
    assert status.is_ended is False
    meta = redis.hgetall(f"meeting:{meeting_id}:participant:{participant_id}:meta")
    assert meta[b"stream_session_id"] == b"session-new"
    assert meta[b"last_processed_sequence"] == b"-1"


def test_delayed_audio_from_retired_capture_session_is_ignored(monkeypatch):
    redis = FakeRedis()
    meeting_id = uuid.uuid4()
    participant_id = uuid.uuid4()
    meeting = type("MeetingStub", (), {"status": MeetingStatus.LIVE, "full_name": "QA"})()
    db = _MeetingDb(meeting)
    monkeypatch.setattr(meeting_stream_service, "get_redis", lambda: redis)
    pcm = _pcm(np.ones(1600, dtype=np.float32) * 0.1)
    old = AudioChunkPayload(
        stream_session_id="session-old",
        participant_id=participant_id,
        sequence=4,
        start_ms=0,
        end_ms=100,
        pcm_base64=pcm,
    )
    new = old.model_copy(update={"stream_session_id": "session-new", "sequence": 0})
    delayed_old = old.model_copy(update={"sequence": 5, "start_ms": 100, "end_ms": 200})

    assert meeting_stream_service.ingest_audio_chunk(db, meeting_id, old).status == "accepted"
    assert meeting_stream_service.ingest_audio_chunk(db, meeting_id, new).status == "accepted"
    assert (
        meeting_stream_service.ingest_audio_chunk(db, meeting_id, delayed_old).status
        == "duplicate"
    )

    meta = redis.hgetall(f"meeting:{meeting_id}:participant:{participant_id}:meta")
    assert meta[b"stream_session_id"] == b"session-new"
    assert meta[b"last_received_sequence"] == b"0"


def test_latency_debug_propagates_correlation_without_audio_or_text(monkeypatch):
    redis = FakeRedis()
    stream_key = _stream_key()
    redis.xgroup_create(stream_key, worker.CONSUMER_GROUP_NAME, mkstream=True)
    worker.audio_buffers.clear()
    events = []
    monkeypatch.setattr(worker, "LATENCY_DEBUG", True)
    monkeypatch.setattr(worker, "transcribe_window", lambda *_args, **_kwargs: "diagnostic-result")
    monkeypatch.setattr(worker, "publish_live_transcript", lambda **item: events.append(item) or item)
    speech = (0.15 * np.sin(np.linspace(0, 400 * np.pi, worker.SAMPLE_RATE))).astype(np.float32)
    data = _data(_pcm(speech), 7, is_end=True)
    data.update({
        b"stream_session_id": b"session-latency-test",
        b"capture_started_at_ms": b"1000",
        b"chunk_ready_at_ms": b"2000",
        b"client_sent_at_ms": b"2001",
        b"api_received_at_ms": b"2002",
        b"redis_enqueued_at_ms": b"2003",
    })

    worker.process_stream_chunk(redis, _Db(), stream_key, "1-8", data)

    assert len(events) == 2
    assert events[0]["display_state"] == "recognizing"
    assert events[1]["display_state"] == "final"
    timing = events[1]["timing"]
    assert timing["stream_session_id"] == "session-latency-test"
    assert timing["sequence"] == 7
    assert timing["t0_capture_started_ms"] == 1000
    assert timing["t4_redis_enqueued_ms"] == 2003
    assert timing["t5_worker_received_ms"] >= 2003
    assert timing["t6_vad_started_ms"] <= timing["t7_vad_ended_ms"]
    assert timing["t8_stt_started_ms"] <= timing["t9_stt_ended_ms"]
    assert "pcm_base64" not in timing
    assert "text" not in timing
