"""Small provider boundary for non-canonical meeting captions.

The default provider is a stateful sherpa-onnx ZipFormer decoder.  It is kept
deliberately independent from the canonical PhoWhisper pipeline: no text from
this module is ever persisted as canonical meeting truth.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class LiveASRUpdate:
    text: str
    decode_ms: float
    audio_seconds: float

    @property
    def rtf(self) -> float:
        return (self.decode_ms / 1000.0) / max(self.audio_seconds, 0.001)


class LiveASRProvider(Protocol):
    """Minimal lifecycle needed by the dedicated Redis streaming worker."""

    name: str

    def create_stream(self, stream_id: str) -> None: ...

    def accept_audio(self, stream_id: str, samples: np.ndarray) -> LiveASRUpdate: ...

    def get_partial(self, stream_id: str) -> str: ...

    def finalize(self, stream_id: str) -> LiveASRUpdate: ...

    def reset(self, stream_id: str) -> None: ...

    def close(self) -> None: ...


def normalize_zipformer_text(text: str) -> str:
    """Turn the model's uppercase surface into readable Vietnamese captions."""
    clean = " ".join(str(text or "").split())
    if not clean:
        return ""
    if clean == clean.upper():
        clean = clean.lower()
        clean = clean[:1].upper() + clean[1:]
    return clean


def is_obvious_streaming_garbage(text: str) -> bool:
    """Deterministic UI guard only; it never tries to rewrite ASR semantics."""
    tokens = re.findall(r"\w+", text.casefold(), flags=re.UNICODE)
    if not tokens:
        return True
    if len(tokens) >= 5 and len(set(tokens[-5:])) == 1:
        return True
    if len(text) >= 24 and len(set(text.casefold().replace(" ", ""))) <= 3:
        return True
    return False


class ZipformerLiveASRProvider:
    """One loaded recognizer with one lightweight decoder state per stream."""

    name = "zipformer"

    def __init__(self, *, model_dir: str | Path, num_threads: int = 1) -> None:
        # These must be set before importing sherpa/onnxruntime.  setdefault keeps an
        # operator's explicit deployment values authoritative.
        for variable in (
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
        ):
            os.environ.setdefault(variable, str(num_threads))

        import sherpa_onnx

        root = Path(model_dir)
        required = {
            "tokens": root / "config.json",
            "encoder": root / "encoder-epoch-31-avg-11-chunk-32-left-128.fp16.onnx",
            "decoder": root / "decoder-epoch-31-avg-11-chunk-32-left-128.fp16.onnx",
            "joiner": root / "joiner-epoch-31-avg-11-chunk-32-left-128.fp16.onnx",
        }
        missing = [str(path) for path in required.values() if not path.is_file()]
        if missing:
            raise FileNotFoundError(
                "ZipFormer model artifacts must be installed before worker startup: "
                + ", ".join(missing)
            )

        started = time.perf_counter()
        self._recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(required["tokens"]),
            encoder=str(required["encoder"]),
            decoder=str(required["decoder"]),
            joiner=str(required["joiner"]),
            num_threads=num_threads,
            sample_rate=16000,
            feature_dim=80,
            decoding_method="greedy_search",
            enable_endpoint_detection=False,
            provider="cpu",
        )
        self.load_seconds = time.perf_counter() - started
        self._streams: dict[str, object] = {}
        self._audio_seconds: dict[str, float] = {}
        self._lock = threading.RLock()

    def create_stream(self, stream_id: str) -> None:
        with self._lock:
            if stream_id not in self._streams:
                self._streams[stream_id] = self._recognizer.create_stream()
                self._audio_seconds[stream_id] = 0.0

    def _decode_ready(self, stream: object) -> float:
        started = time.perf_counter()
        while self._recognizer.is_ready(stream):
            self._recognizer.decode_stream(stream)
        return (time.perf_counter() - started) * 1000.0

    def accept_audio(self, stream_id: str, samples: np.ndarray) -> LiveASRUpdate:
        pcm = np.asarray(samples, dtype=np.float32).reshape(-1)
        with self._lock:
            self.create_stream(stream_id)
            stream = self._streams[stream_id]
            stream.accept_waveform(16000, pcm)
            self._audio_seconds[stream_id] += len(pcm) / 16000.0
            decode_ms = self._decode_ready(stream)
            text = normalize_zipformer_text(self._recognizer.get_result(stream))
            return LiveASRUpdate(text, decode_ms, self._audio_seconds[stream_id])

    def get_partial(self, stream_id: str) -> str:
        with self._lock:
            stream = self._streams.get(stream_id)
            if stream is None:
                return ""
            return normalize_zipformer_text(self._recognizer.get_result(stream))

    def finalize(self, stream_id: str) -> LiveASRUpdate:
        with self._lock:
            stream = self._streams.get(stream_id)
            if stream is None:
                return LiveASRUpdate("", 0.0, 0.0)
            stream.input_finished()
            decode_ms = self._decode_ready(stream)
            text = normalize_zipformer_text(self._recognizer.get_result(stream))
            audio_seconds = self._audio_seconds.get(stream_id, 0.0)
            self._streams.pop(stream_id, None)
            self._audio_seconds.pop(stream_id, None)
            return LiveASRUpdate(text, decode_ms, audio_seconds)

    def reset(self, stream_id: str) -> None:
        with self._lock:
            self._streams.pop(stream_id, None)
            self._audio_seconds.pop(stream_id, None)

    def close(self) -> None:
        with self._lock:
            self._streams.clear()
            self._audio_seconds.clear()


def create_live_asr_provider() -> LiveASRProvider | None:
    """Create the configured true-streaming provider; PhoWhisper uses legacy code."""
    provider = os.getenv("LIVE_ASR_PROVIDER", "zipformer").strip().casefold()
    if provider == "phowhisper":
        return None
    if provider != "zipformer":
        raise ValueError(f"Unsupported LIVE_ASR_PROVIDER={provider!r}")
    return ZipformerLiveASRProvider(
        model_dir=os.getenv(
            "ZIPFORMER_MODEL_DIR",
            "models/zipformer-30m-rnnt-streaming-6000h",
        ),
        num_threads=int(os.getenv("ZIPFORMER_NUM_THREADS", "1")),
    )
