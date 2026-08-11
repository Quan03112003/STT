"""Voice-to-text bằng Whisper/PhoWhisper (faster-whisper, chạy local trên CPU/GPU).

Pipeline: decode -> bandpass giọng nói -> khử nhạc nền/ồn -> VAD -> transcribe.
"""

from dataclasses import dataclass
from functools import lru_cache

import noisereduce as nr
import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.audio import decode_audio
from scipy.signal import butter, sosfilt

from src.config import get_settings

SAMPLE_RATE = 16000

# Ngưỡng nền ồn (dBFS) cho chế độ auto.
NOISE_FLOOR_THRESHOLD_DB = -38.0
# Dải tần giọng nói (Hz): cắt bass nhạc + nhiễu siêu cao ngoài speech.
SPEECH_LOW_HZ = 80
SPEECH_HIGH_HZ = 7600


@dataclass
class TranscriptionResult:
    text: str
    language: str
    duration: float  # giây
    denoised: bool  # đã áp dụng khử ồn/nhạc nền hay không


@dataclass
class TranscriptionSegment:
    """Một câu Whisper có mốc thời gian — map vào `transcript_segments`."""

    start_ms: int
    end_ms: int
    text: str


def _ensure_cuda_dlls() -> None:
    """Cho CTranslate2 tìm thấy cuBLAS/cuDNN đi kèm torch (không cần cài CUDA riêng)."""
    import os

    try:
        import torch

        torch_lib = os.path.join(os.path.dirname(torch.__file__), "lib")
        if os.path.isdir(torch_lib):
            os.add_dll_directory(torch_lib)
            os.environ["PATH"] = torch_lib + os.pathsep + os.environ.get("PATH", "")
    except ImportError:
        pass


def release_whisper_model() -> None:
    """Giải phóng VRAM của Whisper (nhường chỗ cho LLM local trên GPU 4GB)."""
    import gc

    get_whisper_model.cache_clear()
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


@lru_cache
def get_whisper_model() -> WhisperModel:
    """Load Whisper model một lần duy nhất; GPU lỗi thì tự rơi về CPU."""
    settings = get_settings()
    if settings.whisper_device == "cuda":
        _ensure_cuda_dlls()
        try:
            return WhisperModel(
                settings.whisper_model_size,
                device="cuda",
                compute_type=settings.whisper_compute_type,
            )
        except Exception as e:
            print(f"GPU không dùng được ({e}); chuyển sang CPU int8...")
            return WhisperModel(settings.whisper_model_size, device="cpu", compute_type="int8")
    return WhisperModel(
        settings.whisper_model_size,
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
    )


def estimate_noise_floor_db(audio: np.ndarray) -> float:
    """Ước lượng nền ồn: RMS của 10% frame nhỏ nhất (các khoảng không có tiếng nói)."""
    frame_size = int(0.05 * SAMPLE_RATE)  # frame 50ms
    n_frames = len(audio) // frame_size
    if n_frames == 0:
        return -100.0
    frames = audio[: n_frames * frame_size].reshape(n_frames, frame_size)
    rms_per_frame = np.sqrt((frames**2).mean(axis=1))
    noise_floor = float(np.percentile(rms_per_frame, 10))
    return 20 * np.log10(noise_floor + 1e-10)


def detect_background_music(audio: np.ndarray) -> bool:
    """Heuristic: nhạc nền thường có năng lượng liên tục ở mid-band ngay cả lúc 'nghỉ nói'."""
    frame_size = int(0.05 * SAMPLE_RATE)
    n_frames = len(audio) // frame_size
    if n_frames < 8:
        return False

    frames = audio[: n_frames * frame_size].reshape(n_frames, frame_size)
    # FFT nhanh theo frame — năng lượng 200–2000 Hz (vùng nhạc bed / beat)
    window = np.hanning(frame_size)
    specs = np.abs(np.fft.rfft(frames * window, axis=1))
    freqs = np.fft.rfftfreq(frame_size, d=1.0 / SAMPLE_RATE)
    band = (freqs >= 200) & (freqs <= 2000)
    band_energy = specs[:, band].mean(axis=1)
    quiet = band_energy <= np.percentile(band_energy, 30)
    if quiet.sum() < 3:
        return False
    # Nếu lúc "yên" vẫn còn năng lượng mid-band cao tương đối → khả năng có nhạc nền
    quiet_level = float(np.median(band_energy[quiet]))
    peak_level = float(np.percentile(band_energy, 90))
    return peak_level > 0 and (quiet_level / (peak_level + 1e-10)) > 0.25


def bandpass_speech(audio: np.ndarray) -> np.ndarray:
    """Giữ dải tần giọng nói, giảm bass nhạc và nhiễu cao."""
    sos = butter(
        4,
        [SPEECH_LOW_HZ, SPEECH_HIGH_HZ],
        btype="bandpass",
        fs=SAMPLE_RATE,
        output="sos",
    )
    return sosfilt(sos, audio).astype(np.float32)


def clean_audio(audio: np.ndarray, force: bool = False) -> tuple[np.ndarray, bool]:
    """Khử nhạc nền + tiếng ồn. Trả về (audio, đã_xử_lý)."""
    noise_db = estimate_noise_floor_db(audio)
    has_music = detect_background_music(audio)
    should_clean = force or has_music or noise_db > NOISE_FLOOR_THRESHOLD_DB
    if not should_clean:
        return audio, False

    cleaned = bandpass_speech(audio)

    if has_music:
        # Nhạc nền khá ổn định theo thời gian → spectral gate stationary mạnh hơn
        cleaned = nr.reduce_noise(
            y=cleaned,
            sr=SAMPLE_RATE,
            stationary=True,
            prop_decrease=0.95,
            n_fft=2048,
        )
        # Pass 2: lọc tiếp nhiễu không ổn định (nói chồng, tiếng động)
        cleaned = nr.reduce_noise(
            y=cleaned,
            sr=SAMPLE_RATE,
            stationary=False,
            prop_decrease=0.7,
        )
    else:
        cleaned = nr.reduce_noise(
            y=cleaned,
            sr=SAMPLE_RATE,
            stationary=False,
            prop_decrease=0.85,
        )

    # Chuẩn hóa biên độ sau khi khử (tránh quá nhỏ)
    peak = float(np.max(np.abs(cleaned)) + 1e-8)
    cleaned = (cleaned / peak * 0.95).astype(np.float32)
    return cleaned, True


def _build_initial_prompt() -> str:
    """Mồi Whisper: tiếng Việt chêm tiếng Anh chuyên ngành + từ trong glossary.

    initial_prompt hoạt động như "câu nói trước đó" — Whisper sẽ thiên về
    viết đúng các từ tiếng Anh thay vì phiên âm sai thành tiếng Việt.
    """
    from src.services.punctuation import load_glossary

    base = (
        "Cuộc họp tiếng Việt, có chêm thuật ngữ tiếng Anh chuyên ngành "
        "như deadline, feedback, plan, team, review, deploy, server, API."
    )
    # Chỉ lấy các từ glossary chứa ký tự ASCII (thuật ngữ tiếng Anh):
    # nhét cả cụm tiếng Việt vào prompt mồi làm Whisper decode lệch.
    en_terms = [t for t in load_glossary() if t.isascii()]
    if en_terms:
        # Whisper giới hạn prompt ~224 token, chỉ lấy phần đầu
        base += " Từ khóa: " + ", ".join(en_terms[:25]) + "."
    return base


def transcribe_audio_with_segments(
    audio_path: str,
    language: str | None = None,
    denoise: str | bool | None = None,
) -> tuple[TranscriptionResult, list[TranscriptionSegment]]:
    """STT + danh sách đoạn có `start_ms`/`end_ms` (phục vụ meeting transcript)."""
    settings = get_settings()
    if language is None:
        language = settings.whisper_language or None
    if denoise is None:
        denoise = settings.whisper_denoise
    if isinstance(denoise, bool):
        denoise = "on" if denoise else "off"

    audio = decode_audio(audio_path, sampling_rate=SAMPLE_RATE)
    duration = len(audio) / SAMPLE_RATE

    if denoise == "off":
        apply_denoise = False
    else:
        audio, apply_denoise = clean_audio(audio, force=(denoise == "on"))

    model = get_whisper_model()
    segments_iter, info = model.transcribe(
        audio,
        language=language,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
        beam_size=settings.whisper_beam_size,
        temperature=0.0,
        condition_on_previous_text=False,  # nhanh hơn, giảm lỗi lan theo đoạn trước
        no_speech_threshold=0.5,
        initial_prompt=_build_initial_prompt(),
    )

    timed: list[TranscriptionSegment] = []
    texts: list[str] = []
    for segment in segments_iter:
        text = segment.text.strip()
        if not text:
            continue
        texts.append(text)
        timed.append(
            TranscriptionSegment(
                start_ms=max(0, int(round(segment.start * 1000))),
                end_ms=max(0, int(round(segment.end * 1000))),
                text=text,
            )
        )

    result = TranscriptionResult(
        text=" ".join(texts).strip(),
        language=info.language,
        duration=duration,
        denoised=apply_denoise,
    )
    return result, timed


def transcribe_audio(
    audio_path: str,
    language: str | None = None,
    denoise: str | bool | None = None,
) -> TranscriptionResult:
    """Chuyển file audio (mp3/wav/m4a/...) thành text.

    Args:
        audio_path: đường dẫn file audio.
        language: mã ngôn ngữ (vd "vi", "en"). None = lấy theo config.
        denoise: "auto" | "on"/True | "off"/False. None = lấy theo config.
    """
    result, _ = transcribe_audio_with_segments(audio_path, language=language, denoise=denoise)
    return result
