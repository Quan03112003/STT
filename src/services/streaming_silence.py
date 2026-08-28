"""Xử lý khoảng lặng (Silence Handling) cho Streaming STT — additive-only.

Module nhẹ, chỉ numpy, không import faster_whisper/torch để worker không nặng.
Dùng chung cho streaming_stt_worker và bất kỳ pipeline nào cần VAD đơn giản.

Ngưỡng mặc định -42 dBFS ~= RMS 0.008 (khớp live_stt.SILENCE_RMS).
"""

from __future__ import annotations

import numpy as np


DEFAULT_THRESHOLD_DB: float = -42.0
DEFAULT_THRESHOLD_RMS: float = 10 ** (DEFAULT_THRESHOLD_DB / 20.0)  # ~0.00794
DEFAULT_FRAME_MS: int = 30
DEFAULT_PAUSE_MS: int = 600
DEFAULT_MIN_SPEECH_MS: int = 1000
DEFAULT_PURE_SPEECH_RATIO: float = 0.15
DEFAULT_PURE_MIN_SPEECH_MS: int = 200
SAMPLE_RATE: int = 16000


def compute_audio_rms_db(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:  # noqa: ARG001
    """Tính RMS dBFS của audio float32 [-1,1]. Trả -100 nếu câm tuyệt đối."""
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    if pcm.size == 0:
        return -100.0
    # sanitize trước khi đo
    np.nan_to_num(pcm, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    pcm = np.clip(pcm, -1.0, 1.0)
    rms = float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2) + 1e-12))
    if rms < 1e-9:
        return -100.0
    return float(20.0 * np.log10(rms + 1e-10))


def is_audio_silent(
    audio: np.ndarray,
    threshold_db: float = DEFAULT_THRESHOLD_DB,
    sample_rate: int = SAMPLE_RATE,
) -> bool:
    """True nếu toàn bộ audio dưới ngưỡng (pure silence)."""
    return compute_audio_rms_db(audio, sample_rate=sample_rate) < threshold_db


def _frame_rms_db(frames: np.ndarray) -> np.ndarray:
    """Tính dB cho từng frame (frames: [n_frames, frame_len])."""
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    # tránh log(0)
    return 20.0 * np.log10(rms + 1e-10)


def detect_speech_and_silence(
    audio: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    frame_ms: int = DEFAULT_FRAME_MS,
    hop_ms: int | None = None,
    threshold_db: float = DEFAULT_THRESHOLD_DB,
    min_speech_ms: int = DEFAULT_MIN_SPEECH_MS,
    pause_ms: int = DEFAULT_PAUSE_MS,
    pure_speech_ratio: float = DEFAULT_PURE_SPEECH_RATIO,
    pure_min_speech_ms: int = DEFAULT_PURE_MIN_SPEECH_MS,
) -> dict:
    """Phân tích VAD frame 30ms, trả dict chuẩn cho worker.

    Returns:
        dict với keys: rms_db, speech_ratio, speech_duration_ms,
        trailing_silence_ms, leading_silence_ms, pure_silence,
        should_finalize_on_silence
    """
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    if pcm.size == 0:
        return {
            "rms_db": -100.0,
            "speech_ratio": 0.0,
            "speech_duration_ms": 0,
            "trailing_silence_ms": 0,
            "leading_silence_ms": 0,
            "pure_silence": True,
            "should_finalize_on_silence": False,
        }
    np.nan_to_num(pcm, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    pcm = np.clip(pcm, -1.0, 1.0).astype(np.float32, copy=False)

    rms_db = compute_audio_rms_db(pcm, sample_rate=sample_rate)

    if hop_ms is None:
        hop_ms = frame_ms
    frame_len = max(1, int(sample_rate * frame_ms / 1000))
    hop_len = max(1, int(sample_rate * hop_ms / 1000))

    # Trượt frame non-overlap hoặc overlap tùy hop
    n_frames = 1 + max(0, (len(pcm) - frame_len) // hop_len) if len(pcm) >= frame_len else 1
    # Nếu audio ngắn hơn 1 frame thì lấy cả audio làm 1 frame
    if len(pcm) < frame_len:
        frames = pcm.reshape(1, -1)
        # pad để tính đúng? không cần, đã reshape
        frame_dbs = np.array([rms_db], dtype=float)
    else:
        # build frames
        frames = np.lib.stride_tricks.sliding_window_view(pcm, window_shape=frame_len)[::hop_len]  # type: ignore
        # sliding_window_view có thể trả nhiều hơn n_frames nếu hop!=1, cắt lại
        if frames.shape[0] > n_frames:
            frames = frames[:n_frames]
        frame_dbs = _frame_rms_db(frames)

    is_silence_frame = frame_dbs < threshold_db
    total = len(frame_dbs)
    speech_frames = int(np.sum(~is_silence_frame))
    speech_ratio = float(speech_frames / total) if total > 0 else 0.0
    # duration tính theo frame_ms (hop_ms nếu overlap thì ước lượng gần đúng)
    speech_duration_ms = int(speech_frames * frame_ms) if hop_ms == frame_ms else int(speech_frames * hop_ms)

    # trailing: đếm liên tục từ cuối
    trailing = 0
    for is_sil in reversed(is_silence_frame):
        if is_sil:
            trailing += 1
        else:
            break
    trailing_silence_ms = int(trailing * (hop_ms if hop_ms is not None else frame_ms))

    leading = 0
    for is_sil in is_silence_frame:
        if is_sil:
            leading += 1
        else:
            break
    leading_silence_ms = int(leading * (hop_ms if hop_ms is not None else frame_ms))

    # pure silence: gần như không có speech
    pure_silence = (speech_ratio < pure_speech_ratio) and (speech_duration_ms < pure_min_speech_ms)

    should_finalize = (not pure_silence) and (speech_duration_ms >= min_speech_ms) and (trailing_silence_ms >= pause_ms)

    return {
        "rms_db": float(rms_db),
        "speech_ratio": float(speech_ratio),
        "speech_duration_ms": int(speech_duration_ms),
        "trailing_silence_ms": int(trailing_silence_ms),
        "leading_silence_ms": int(leading_silence_ms),
        "pure_silence": bool(pure_silence),
        "should_finalize_on_silence": bool(should_finalize),
    }


# Alias dùng chung cho pipeline khác (transcription.py có thể import)
def detect_audio_silence_pause(
    audio: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    threshold_db: float = DEFAULT_THRESHOLD_DB,
    pause_ms: int = DEFAULT_PAUSE_MS,
    min_speech_ms: int = DEFAULT_MIN_SPEECH_MS,
) -> bool:
    """Shortcut trả should_finalize_on_silence."""
    return bool(
        detect_speech_and_silence(
            audio,
            sample_rate=sample_rate,
            threshold_db=threshold_db,
            pause_ms=pause_ms,
            min_speech_ms=min_speech_ms,
        )["should_finalize_on_silence"]
    )
