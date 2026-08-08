"""Realtime STT 1 mic: ghi liên tục + nhận dạng từng chunk.

Không phải stream từng từ (Whisper không hỗ trợ native). Cách làm:
ghi mic → mỗi `chunk_seconds` cắt 1 đoạn → Whisper → in ngay, trong lúc vẫn ghi tiếp.

Đầu ra chuẩn: list[{text, start, duration}]

Dùng:
    from src.services.live_stt import live_transcribe
    result = live_transcribe(chunk_seconds=3, max_seconds=30)
    print(result.segments_json())
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from src.config import get_settings
from src.services.transcription import (
    SAMPLE_RATE,
    TranscriptSegment,
    get_whisper_model,
    transcribe_array,
)

# Bỏ qua chunk quá nhỏ / im lặng (RMS)
SILENCE_RMS = 0.008


@dataclass
class LiveChunk:
    index: int
    start_s: float
    end_s: float
    text: str
    segments: list[TranscriptSegment] = field(default_factory=list)


@dataclass
class LiveResult:
    text: str
    segments: list[TranscriptSegment] = field(default_factory=list)

    def segments_json(self) -> list[dict]:
        return [s.to_dict() for s in self.segments]


@dataclass
class MicDevice:
    id: int
    name: str
    hostapi: str
    is_default: bool = False


# Ẩn thiết bị ảo / không phải mic thật khi chọn (Discord cũng không dùng)
_SKIP_NAME_PARTS = (
    "mapper",
    "primary sound capture",
    "stereo mix",
    "pc speaker",
    "what u hear",
    "loopback",
)


def get_default_input_id() -> int | None:
    """ID mic mặc định Windows (= Discord khi chọn Default)."""
    import sounddevice as sd

    try:
        dev = sd.default.device
        if isinstance(dev, (list, tuple)) and len(dev) >= 1 and dev[0] is not None:
            return int(dev[0])
        if isinstance(dev, int):
            return int(dev)
    except Exception:
        pass
    try:
        return int(sd.query_devices(kind="input")["index"])
    except Exception:
        return None


def list_input_devices(*, all_devices: bool = False) -> list[MicDevice]:
    """Liệt kê mic. Mặc định chỉ mic thật; all_devices=True thì hiện hết."""
    import sounddevice as sd

    hostapis = sd.query_hostapis()
    default_id = get_default_input_id()
    out: list[MicDevice] = []

    for i, d in enumerate(sd.query_devices()):
        if int(d["max_input_channels"]) <= 0:
            continue
        name = str(d["name"])
        low = name.lower()
        if not all_devices and any(p in low for p in _SKIP_NAME_PARTS):
            continue
        api_idx = int(d["hostapi"])
        api_name = str(hostapis[api_idx]["name"]) if api_idx < len(hostapis) else "?"
        out.append(
            MicDevice(
                id=i,
                name=name,
                hostapi=api_name,
                is_default=(default_id is not None and i == default_id),
            )
        )

    # Ưu tiên: default trước, rồi WASAPI, rồi còn lại
    def _sort_key(m: MicDevice) -> tuple:
        wasapi = 0 if "wasapi" in m.hostapi.lower() else 1
        return (0 if m.is_default else 1, wasapi, m.id)

    out.sort(key=_sort_key)
    return out


def format_mic_list(devices: list[MicDevice]) -> str:
    lines = []
    for m in devices:
        tag = "  << Discord/Windows DEFAULT" if m.is_default else ""
        lines.append(f"  {m.id}: {m.name}  [{m.hostapi}]{tag}")
    return "\n".join(lines)


def test_mic_level(device: int | None = None, seconds: float = 3.0) -> float:
    """Đo nhanh mic — nói 'alo', thanh cao = đúng mic (như Discord đang nghe)."""
    import sounddevice as sd

    print(f"[test] {seconds:.0f}s — hãy nói 'alo alo' vào mic Discord của bạn...", flush=True)
    audio = sd.rec(
        int(seconds * SAMPLE_RATE),
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="float32",
        device=device,
    )
    sd.wait()
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    rms = float(np.sqrt(np.mean(np.square(pcm)) + 1e-12))
    peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
    bar = int(min(40, max(0, rms * 400)))
    print(f"[test] RMS={rms:.4f} peak={peak:.3f} |{'█' * bar}{'░' * (40 - bar)}|", flush=True)
    if rms < 0.005:
        print(
            "[test] Quá nhỏ → sai mic, mic tắt, hoặc Discord đang Exclusive Mode.",
            flush=True,
        )
    else:
        print("[test] OK — đây là mic đang nhận tiếng (giống Discord).", flush=True)
    return rms


def live_transcribe(
    *,
    chunk_seconds: float = 3.0,
    max_seconds: float | None = None,
    device: int | None = None,
    language: str | None = None,
    beam_size: int | None = None,
    on_chunk: Callable[[LiveChunk], None] | None = None,
    stop_event: threading.Event | None = None,
) -> LiveResult:
    """Ghi mic + nhận dạng realtime theo chunk.

    Returns:
        LiveResult với text ghép + segments [{text, start, duration}].
    """
    import sounddevice as sd

    get_whisper_model()
    settings = get_settings()
    if beam_size is None:
        beam_size = min(2, settings.whisper_beam_size)

    audio_q: queue.Queue[np.ndarray | None] = queue.Queue()
    stop = stop_event or threading.Event()
    chunk_frames = int(chunk_seconds * SAMPLE_RATE)

    def _callback(indata, frames, time_info, status) -> None:  # noqa: ARG001
        if status:
            print(f"[mic] {status}", file=sys.stderr)
        mono = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
        audio_q.put(np.asarray(mono, dtype=np.float32).reshape(-1))

    all_segments: list[TranscriptSegment] = []
    parts: list[str] = []
    buf = np.zeros(0, dtype=np.float32)
    chunk_idx = 0
    t0 = time.perf_counter()

    stream = sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="float32",
        device=device,
        blocksize=int(0.1 * SAMPLE_RATE),
        callback=_callback,
    )

    try:
        stream.start()
        print(
            f"[live] Mic ON — chunk={chunk_seconds}s, "
            f"max={max_seconds or '∞'}s. Nói đi, Ctrl+C để dừng.",
            flush=True,
        )
        while not stop.is_set():
            if max_seconds is not None and (time.perf_counter() - t0) >= max_seconds:
                break
            try:
                piece = audio_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if piece is None:
                break
            buf = np.concatenate([buf, piece])

            while len(buf) >= chunk_frames:
                chunk = buf[:chunk_frames]
                buf = buf[chunk_frames:]
                start_s = chunk_idx * chunk_seconds
                end_s = start_s + chunk_seconds
                segs = _stt_chunk(
                    chunk, language=language, beam_size=beam_size, time_offset=start_s
                )
                chunk_idx += 1
                if not segs:
                    continue
                text = " ".join(s.text for s in segs)
                parts.append(text)
                all_segments.extend(segs)
                result = LiveChunk(
                    index=chunk_idx, start_s=start_s, end_s=end_s, text=text, segments=segs
                )
                if on_chunk:
                    on_chunk(result)
                else:
                    print(f"[{start_s:5.1f}-{end_s:5.1f}s] {text}", flush=True)

        if len(buf) >= int(0.6 * SAMPLE_RATE):
            start_s = chunk_idx * chunk_seconds
            end_s = start_s + len(buf) / SAMPLE_RATE
            segs = _stt_chunk(
                buf, language=language, beam_size=beam_size, time_offset=start_s
            )
            if segs:
                text = " ".join(s.text for s in segs)
                parts.append(text)
                all_segments.extend(segs)
                result = LiveChunk(
                    index=chunk_idx + 1,
                    start_s=start_s,
                    end_s=end_s,
                    text=text,
                    segments=segs,
                )
                if on_chunk:
                    on_chunk(result)
                else:
                    print(f"[{start_s:5.1f}-{end_s:5.1f}s] {text}", flush=True)
    except KeyboardInterrupt:
        print("\n[live] Dừng (Ctrl+C).", flush=True)
    finally:
        stream.stop()
        stream.close()

    return LiveResult(text=" ".join(parts).strip(), segments=all_segments)


def _stt_chunk(
    audio: np.ndarray,
    *,
    language: str | None,
    beam_size: int,
    time_offset: float,
) -> list[TranscriptSegment]:
    rms = float(np.sqrt(np.mean(np.square(audio)) + 1e-12))
    if rms < SILENCE_RMS:
        return []
    result = transcribe_array(
        audio, language=language, beam_size=beam_size, time_offset=time_offset
    )
    return result.segments
