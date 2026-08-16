"""Voice-to-text bằng Whisper/PhoWhisper (faster-whisper, chạy local trên CPU/GPU).

Pipeline: decode -> bandpass giọng nói -> khử nhạc nền/ồn -> VAD -> transcribe.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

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
class TranscriptSegment:
    """Một đoạn nhận dạng — form xuất chuẩn."""

    text: str
    start: float  # giây
    duration: float  # giây

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "start": round(float(self.start), 3),
            "duration": round(float(self.duration), 3),
        }


@dataclass
class TimedWord:
    """Một từ kèm timestamp (dùng gán speaker sau diarize)."""

    text: str
    start: float
    end: float
    # Xác suất faster-whisper gán cho từ này (0..1) — None với nhánh không có (fallback
    # cả-đoạn-1-khối bên dưới). Dùng cho HITL #1 tính năng hợp đồng, xem `confidence_scorer.py`.
    confidence: float | None = None

    @property
    def mid(self) -> float:
        return (self.start + self.end) / 2.0


@dataclass
class TranscriptionResult:
    text: str
    language: str
    duration: float  # giây
    denoised: bool  # đã áp dụng khử ồn/nhạc nền hay không
    segments: list[TranscriptSegment] = field(default_factory=list)

    def segments_json(self) -> list[dict]:
        return [s.to_dict() for s in self.segments]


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


# True khi CUDA load/runtime lỗi → mọi lần sau dùng CPU
_whisper_force_cpu = False


def release_whisper_model() -> None:
    """Giải phóng model Whisper đã cache và VRAM nếu có."""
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
    """Load Whisper model một lần; GPU lỗi thì tự rơi về CPU int8."""
    global _whisper_force_cpu

    settings = get_settings()
    want_cuda = settings.whisper_device == "cuda" and not _whisper_force_cpu
    cpu_threads = int(getattr(settings, "whisper_cpu_threads", 0) or 0)

    kwargs = {}
    if cpu_threads > 0:
        kwargs["cpu_threads"] = cpu_threads

    if want_cuda:
        _ensure_cuda_dlls()
        try:
            return WhisperModel(
                settings.whisper_model_size,
                device="cuda",
                compute_type=settings.whisper_compute_type,
                **kwargs,
            )
        except Exception as e:
            print(f"GPU không dùng được ({e}); chuyển sang CPU int8...")
            _whisper_force_cpu = True

    return WhisperModel(
        settings.whisper_model_size,
        device="cpu" if _whisper_force_cpu else settings.whisper_device,
        compute_type="int8" if _whisper_force_cpu else settings.whisper_compute_type,
        **kwargs,
    )


def _transcribe_or_cpu_fallback(model: WhisperModel, audio, **kwargs):
    """Transcribe và materialize generator; CUDA runtime lỗi → thử lại bằng CPU."""
    global _whisper_force_cpu

    def _run(m: WhisperModel):
        segments, info = m.transcribe(audio, **kwargs)
        return list(segments), info

    try:
        return _run(model)
    except RuntimeError as e:
        msg = str(e).lower()
        if _whisper_force_cpu or not any(x in msg for x in ("cublas", "cudnn", "cuda")):
            raise

        print(f"Whisper CUDA runtime lỗi ({e}); chuyển sang CPU int8...")
        _whisper_force_cpu = True
        get_whisper_model.cache_clear()
        return _run(get_whisper_model())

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
    """STT + danh sách đoạn có start_ms/end_ms phục vụ meeting transcript."""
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
    raw_segments, info = _transcribe_or_cpu_fallback(
        model,
        audio,
        language=language,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
        beam_size=settings.whisper_beam_size,
        temperature=0.0,
        condition_on_previous_text=False,
        no_speech_threshold=0.5,
        word_timestamps=True,
        initial_prompt=_build_initial_prompt(),
    )

    seg_list = _collect_segments(raw_segments, audio_duration=duration)
    text = " ".join(s.text for s in seg_list).strip()

    timed = [
        TranscriptionSegment(
            start_ms=max(0, int(round(s.start * 1000))),
            end_ms=max(0, int(round((s.start + s.duration) * 1000))),
            text=s.text,
        )
        for s in seg_list
    ]

    result = TranscriptionResult(
        text=text,
        language=info.language,
        duration=duration,
        denoised=apply_denoise,
        segments=seg_list,
    )
    return result, timed


def transcribe_audio(
    audio_path: str,
    language: str | None = None,
    denoise: str | bool | None = None,
) -> TranscriptionResult:
    """Chuyển file audio (mp3/wav/m4a/...) thành text."""
    result, _ = transcribe_audio_with_segments(
        audio_path,
        language=language,
        denoise=denoise,
    )
    return result

def collect_timed_words(segments) -> list[TimedWord]:
    """Lấy word-level timestamps + confidence (`w.probability`) từ output faster-whisper."""
    out: list[TimedWord] = []
    for segment in segments:
        words = getattr(segment, "words", None) or []
        if words:
            for w in words:
                text = (getattr(w, "word", None) or "").strip()
                if not text:
                    continue
                start = getattr(w, "start", None)
                end = getattr(w, "end", None)
                if start is None or end is None:
                    continue
                prob = getattr(w, "probability", None)
                out.append(
                    TimedWord(
                        text=text,
                        start=float(start),
                        end=float(end),
                        confidence=float(prob) if prob is not None else None,
                    )
                )
            continue
        # fallback: cả segment coi như 1 khối — không có probability per-word ở đây
        text = (segment.text or "").strip()
        if text:
            out.append(
                TimedWord(
                    text=text,
                    start=float(segment.start),
                    end=float(segment.end),
                )
            )
    return out


def transcribe_pcm_words(
    audio: np.ndarray,
    language: str | None = None,
    *,
    vad_filter: bool = True,
    use_glossary_prompt: bool = False,
    beam_size: int | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> tuple[list[TimedWord], str, float]:
    """STT buffer 16k mono → (words, full_text, duration_s).

    `on_progress(phan_tram)` được gọi trong lúc duyệt kết quả, 0-99. Gọi từ chính luồng
    đang chạy STT nên tuyệt đối không đụng SQLAlchemy Session ở trong đó.
    """
    settings = get_settings()
    if language is None:
        language = settings.whisper_language or None
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    duration = len(pcm) / SAMPLE_RATE
    if pcm.size == 0:
        return [], "", 0.0

    prompt = (
        _build_initial_prompt()
        if use_glossary_prompt
        else "Cuộc nói chuyện / bài hát tiếng Việt."
    )
    model = get_whisper_model()
    segments, _info = _transcribe_or_cpu_fallback(
        model,
        pcm,
        language=language,
        vad_filter=vad_filter,
        vad_parameters={"min_silence_duration_ms": 400},
        beam_size=beam_size if beam_size is not None else settings.whisper_beam_size,
        temperature=0.0,
        condition_on_previous_text=False,
        no_speech_threshold=0.5,
        compression_ratio_threshold=2.4,
        word_timestamps=True,
        initial_prompt=prompt,
    )
    # exhaust generator once — đoạn chỉ thực sự được giải mã khi duyệt tới, nên vòng lặp
    # này cũng là chỗ duy nhất biết được đã xử lý tới đâu. `segment.end` là vị trí trên
    # trục thời gian -> tiến độ THẬT, không phải đoán theo thời gian trôi.
    raw = []
    moc_cuoi = -1
    for segment in segments:
        raw.append(segment)
        if on_progress and duration > 0:
            pt = min(99, int(float(segment.end) * 100 / duration))
            if pt > moc_cuoi:
                moc_cuoi = pt
                on_progress(pt)

    words = collect_timed_words(raw)
    text = " ".join(w.text for w in words).strip()
    if not text:
        text = " ".join(
            (s.text or "").strip() for s in raw if (s.text or "").strip()
        ).strip()
    return words, text, duration


def _collect_segments(segments, audio_duration: float | None = None) -> list[TranscriptSegment]:
    """Gom segment Whisper → [{text, start, duration}], sửa timestamp lỗi nếu cần."""
    raw = list(segments)
    starts: list[float] = []
    ends: list[float] = []
    texts: list[str] = []

    for segment in raw:
        text = segment.text.strip()
        if not text:
            continue
        start = float(segment.start)
        end = float(segment.end)
        words = getattr(segment, "words", None) or []
        if words:
            w_starts = [float(w.start) for w in words if getattr(w, "start", None) is not None]
            w_ends = [float(w.end) for w in words if getattr(w, "end", None) is not None]
            if w_starts and w_ends and w_ends[-1] > w_starts[0]:
                start, end = w_starts[0], w_ends[-1]
        texts.append(text)
        starts.append(start)
        ends.append(end)

    # Một số bản CT2 trả end ≈ start dù text dài → nội suy theo mốc kế tiếp
    out: list[TranscriptSegment] = []
    for i, text in enumerate(texts):
        start = starts[i]
        end = ends[i]
        if end <= start + 0.25:
            if i + 1 < len(starts):
                end = max(start + 0.25, starts[i + 1])
            elif audio_duration is not None:
                end = max(start + 0.25, float(audio_duration))
            else:
                # ước lượng thô: ~12 ký tự/giây tiếng Việt nói
                end = start + max(0.5, len(text) / 12.0)
        out.append(
            TranscriptSegment(text=text, start=start, duration=max(0.0, end - start))
        )
    return out


def write_segments_json(path: str | Path, segments: list[TranscriptSegment] | list[dict]) -> Path:
    """Ghi mảng [{text, start, duration}, ...] ra file .json."""
    import json

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        s.to_dict() if isinstance(s, TranscriptSegment) else s for s in segments
    ]
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def transcribe_array(
    audio: np.ndarray,
    language: str | None = None,
    *,
    beam_size: int | None = None,
    time_offset: float = 0.0,
    use_glossary_prompt: bool = True,
) -> TranscriptionResult:
    """Transcribe buffer float32 mono 16kHz (dùng cho live mic / chunk).

    time_offset: cộng vào start của mỗi segment (live: vị trí trong buổi ghi).
    use_glossary_prompt: False = không mồi thuật ngữ Anh (giảm hallucination EN trên tin tức).
    """
    settings = get_settings()
    if language is None:
        language = settings.whisper_language or None
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    duration = len(pcm) / SAMPLE_RATE
    if pcm.size == 0:
        return TranscriptionResult(
            text="", language=language or "", duration=0.0, denoised=False, segments=[]
        )

    prompt = (
        _build_initial_prompt()
        if use_glossary_prompt
        else "Bản tin thời sự tiếng Việt."
    )
    model = get_whisper_model()
    segments, info = _transcribe_or_cpu_fallback(
        model,
        pcm,
        language=language,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
        beam_size=beam_size if beam_size is not None else settings.whisper_beam_size,
        temperature=0.0,
        condition_on_previous_text=False,
        no_speech_threshold=0.65,
        compression_ratio_threshold=2.2,
        word_timestamps=True,
        initial_prompt=prompt,
    )
    seg_list = _collect_segments(segments, audio_duration=duration)
    if time_offset:
        seg_list = [
            TranscriptSegment(
                text=s.text, start=s.start + time_offset, duration=s.duration
            )
            for s in seg_list
        ]
    text = " ".join(s.text for s in seg_list).strip()
    return TranscriptionResult(
        text=text, language=info.language, duration=duration, denoised=False, segments=seg_list
    )
