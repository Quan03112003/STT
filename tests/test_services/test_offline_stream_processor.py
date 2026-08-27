import numpy as np

from src.services import offline_stream_processor as processor


class FakeRedis:
    def __init__(self):
        self.hashes = {}

    def hset(self, key, field=None, value=None, mapping=None):
        target = self.hashes.setdefault(key, {})
        if mapping:
            target.update({str(k).encode(): str(v).encode() for k, v in mapping.items()})
        elif field is not None:
            target[str(field).encode()] = value if isinstance(value, bytes) else str(value).encode()

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(str(field).encode())

    def delete(self, *keys):
        for key in keys:
            self.hashes.pop(key, None)

def test_phowhisper_batches_same_growing_utterance(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(processor, "get_redis", lambda: redis)
    captured = []

    def fake_process(_meeting_id, fields):
        captured.append(fields)
        return 1

    class ImmediateFuture:
        def done(self):
            return True

        def result(self):
            return 1

    class ImmediatePool:
        def submit(self, function, *args):
            function(*args)
            return ImmediateFuture()

    monkeypatch.setattr(processor, "process_pcm_message", fake_process)
    monkeypatch.setattr(processor, "_window_pool", ImmediatePool())
    meeting_id = __import__("uuid").uuid4()
    pcm = np.full(16_000, 0.02, dtype=np.float32).tobytes()
    for sequence in range(4):
        processor.buffer_pcm_message(
            meeting_id,
            {
                b"sequence": str(sequence).encode(),
                b"start_ms": str(sequence * 1000).encode(),
                b"end_ms": str((sequence + 1) * 1000).encode(),
                b"sample_rate": b"16000",
                b"pcm": pcm,
            },
        )

    assert len(captured) == 2
    assert [item["utterance_id"] for item in captured] == ["0", "0"]
    assert [np.frombuffer(item["pcm"], dtype=np.float32).size for item in captured] == [32_000, 64_000]
    assert all(item["is_final"] == "0" for item in captured)


def test_final_rows_merge_only_without_real_silence():
    rows = [
        {"start_ms": 0, "end_ms": 900, "speaker_label": "Người nói 1", "text": "xin chào"},
        {"start_ms": 1100, "end_ms": 1500, "speaker_label": "Người nói 1", "text": "mọi người"},
        {"start_ms": 2400, "end_ms": 2800, "speaker_label": "Người nói 1", "text": "ý mới"},
    ]

    merged = processor._merge_final_rows(rows)

    assert [row["text"] for row in merged] == ["xin chào mọi người", "ý mới"]


def test_whisper_outro_hallucinations_are_rejected():
    assert processor._is_hallucination("Cảm ơn và hẹn gặp lại")
    assert processor._is_hallucination("Cảm ơn các bạn đã theo dõi!")
    assert not processor._is_hallucination("Cảm ơn anh Nam đã báo cáo")
