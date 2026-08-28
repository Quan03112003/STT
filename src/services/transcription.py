"""Voice-to-text bằng Whisper/PhoWhisper (faster-whisper, chạy local trên CPU/GPU).

Pipeline: decode -> bandpass giọng nói -> khử nhạc nền/ồn -> VAD -> transcribe.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from faster_whisper import WhisperModel

# faster_whisper (+ ctranslate2 no keo theo), noisereduce (tu import torch ben
# trong no) VA scipy.signal (~77MB rieng no, do luong that) chi import LUC GOI
# THAT, khong o top level: STT_BACKEND=modal (Render free tier, khong GPU, RAM
# 512MB) khong bao gio goi cac ham trong file nay, nhung
# audio_pipeline_service.py van "import transcribe_audio" o top level moi khi
# app khoi dong -> neu import module-level thi cac thu vien nang nay nam san
# trong RAM du khong dung toi, gop phan gay OOM da gap that tren production
# (Render bao "Ran out of memory over 512MB") - ke ca luong CHAT thuan tuy
# khong dung STT cung an OOM vi baseline RAM da qua sat 512MB tu luc app boot.

from src.config import get_settings
from src.services.transcript_postprocess import clean_transcript_text, segment_is_reliable

SAMPLE_RATE = 16000

# Ngưỡng nền ồn (dBFS) cho chế độ auto.
NOISE_FLOOR_THRESHOLD_DB = -38.0
# Dải tần giọng nói (Hz): cắt bass nhạc + nhiễu siêu cao ngoài speech.
SPEECH_LOW_HZ = 80
SPEECH_HIGH_HZ = 7600

# Conservative level normalization for Whisper input.  We estimate speech level
# from active 50 ms frames so long silences do not cause excessive amplification.
TARGET_SPEECH_RMS_DB = -20.0
MAX_GAIN_DB = 12.0
MAX_ATTENUATION_DB = 6.0
PEAK_CEILING_DB = -1.0

# Meeting VAD favors recall: keep quiet speakers and pad both sides so Vietnamese
# initials/finals are not clipped.  A 500 ms pause is long enough to split turns
# without fragmenting normal intra-sentence pauses.
MEETING_VAD_PARAMETERS = {
    "threshold": 0.45,
    "neg_threshold": 0.35,
    "min_speech_duration_ms": 200,
    "min_silence_duration_ms": 700,
    "speech_pad_ms": 500,
}

MEETING_INITIAL_PROMPT = (
    "Biên bản cuộc họp tiếng Việt đa ngành, có thể xen thuật ngữ tiếng Anh; "
    "ghi nguyên văn tên người, tổ chức, địa danh, tên sản phẩm, chữ viết tắt và cách viết "
    "Latin của thuật ngữ như REST API, database, machine learning, KPI. "
    "Cách ghi số: ngày 14/8/2026, lúc 9:30, 57,8 km, 29.586 tỷ đồng, 99%, "
    "gói J3-1, XL-NG51, quốc lộ 51."
)
# Benchmark test1: 4 hotwords giảm WER 14.71% -> 13.38%, nhưng 10 hotwords
# làm WER tăng lên 15.44%. Giữ context ngắn để không bias mọi cửa sổ giải mã.
MAX_GLOSSARY_TERMS = 6
MAX_GLOSSARY_CHARS = 180
AUTO_CONTEXT_SECONDS = 30.0
AUTO_CONTEXT_MIN_AUDIO_SECONDS = 12.0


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
    """Giải phóng model Whisper đã cache."""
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
    """Load Whisper model một lần; GPU lỗi (thiếu cuBLAS/torch) → CPU."""
    from faster_whisper import WhisperModel

    global _whisper_force_cpu
    settings = get_settings()
    want_cuda = settings.whisper_device == "cuda" and not _whisper_force_cpu
    cpu_threads = int(settings.whisper_cpu_threads)
    if want_cuda:
        _ensure_cuda_dlls()
        try:
            return WhisperModel(
                settings.whisper_model_size,
                device="cuda",
                compute_type=settings.whisper_compute_type,
                cpu_threads=cpu_threads,
            )
        except Exception as e:
            print(f"GPU không dùng được ({e}); chuyển sang CPU int8...")
            _whisper_force_cpu = True
            return WhisperModel(
                settings.whisper_model_size,
                device="cpu",
                compute_type="int8",
                cpu_threads=cpu_threads,
            )
    return WhisperModel(
        settings.whisper_model_size,
        device="cpu" if _whisper_force_cpu else settings.whisper_device,
        compute_type="int8" if _whisper_force_cpu else settings.whisper_compute_type,
        cpu_threads=cpu_threads,
    )


def _transcribe_or_cpu_fallback(model: WhisperModel, audio, **kwargs):
    """transcribe() và materialize segments; CUDA runtime lỗi → reload CPU."""
    global _whisper_force_cpu

    def _run(m: WhisperModel):
        segments, info = m.transcribe(audio, **kwargs)
        # Lỗi cuBLAS xảy ra khi iterate generator, không phải lúc gọi transcribe()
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
    from scipy.signal import butter, sosfilt

    sos = butter(
        4,
        [SPEECH_LOW_HZ, SPEECH_HIGH_HZ],
        btype="bandpass",
        fs=SAMPLE_RATE,
        output="sos",
    )
    return sosfilt(sos, audio).astype(np.float32)


def prepare_audio_for_stt(audio: np.ndarray) -> np.ndarray:
    """Sanitize and normalize PCM without changing its duration.

    This intentionally avoids aggressive enhancement.  It removes DC offset,
    estimates the level from active frames, applies bounded gain, and enforces a
    peak ceiling.  Duration and sample positions stay unchanged, so word
    timestamps still align with diarization output.
    """
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1).copy()
    if pcm.size == 0:
        return pcm

    np.nan_to_num(pcm, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    pcm -= float(np.mean(pcm, dtype=np.float64))

    frame_size = max(1, int(0.05 * SAMPLE_RATE))
    n_frames = pcm.size // frame_size
    if n_frames:
        frames = pcm[: n_frames * frame_size].reshape(n_frames, frame_size)
        frame_rms = np.sqrt(np.mean(frames * frames, axis=1, dtype=np.float64))
        noise_rms = float(np.percentile(frame_rms, 20))
        # Keep likely speech frames.  The absolute floor prevents digital
        # silence from being treated as a signal and amplified to the gain cap.
        active_floor = max(noise_rms * 2.0, 10 ** (-50.0 / 20.0))
        active = frame_rms[frame_rms >= active_floor]
        if active.size:
            speech_rms = float(np.median(active))
        else:
            # A steady close-mic voice/tone can have little frame-to-frame
            # contrast.  Normalize it unless it is effectively digital silence.
            fallback_rms = float(np.percentile(frame_rms, 70))
            speech_rms = fallback_rms if fallback_rms >= 10 ** (-50.0 / 20.0) else 0.0
    else:
        speech_rms = float(np.sqrt(np.mean(pcm * pcm, dtype=np.float64)))

    if speech_rms > 1e-7:
        current_db = 20.0 * np.log10(speech_rms + 1e-12)
        gain_db = float(
            np.clip(
                TARGET_SPEECH_RMS_DB - current_db,
                -MAX_ATTENUATION_DB,
                MAX_GAIN_DB,
            )
        )
        pcm *= 10.0 ** (gain_db / 20.0)

    peak = float(np.max(np.abs(pcm)))
    peak_ceiling = 10.0 ** (PEAK_CEILING_DB / 20.0)
    if peak > peak_ceiling:
        pcm *= peak_ceiling / peak
    return pcm.astype(np.float32, copy=False)


def clean_audio(audio: np.ndarray, force: bool = False) -> tuple[np.ndarray, bool]:
    """Khử nhạc nền + tiếng ồn. Trả về (audio, đã_xử_lý)."""
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    if pcm.size == 0:
        return pcm.copy(), False

    # Measure quality before normalization; otherwise a quiet clean recording
    # could be mistaken for a noisy one after gain is applied.
    centered = pcm - float(np.mean(pcm, dtype=np.float64))
    noise_db = estimate_noise_floor_db(centered)
    has_music = detect_background_music(centered)
    should_clean = force or has_music or noise_db > NOISE_FLOOR_THRESHOLD_DB
    if not should_clean:
        return prepare_audio_for_stt(centered), False

    # noisereduce tu import torch o module cua no (noisereduce/spectralgate/
    # __init__.py) - lazy import o day de STT_BACKEND=modal (khong dung toi
    # clean_audio()) khong bao gio nap torch vao RAM (~vai tram MB, gop phan
    # gay OOM 512MB tren Render free tier).
    import noisereduce as nr

    cleaned = bandpass_speech(centered)

    if has_music:
        # One conservative stationary pass preserves Vietnamese consonants better
        # than the old 0.95 + second-pass suppression.
        cleaned = nr.reduce_noise(
            y=cleaned,
            sr=SAMPLE_RATE,
            stationary=True,
            prop_decrease=0.65,
            n_fft=2048,
        )
    else:
        cleaned = nr.reduce_noise(
            y=cleaned,
            sr=SAMPLE_RATE,
            stationary=False,
            prop_decrease=0.55,
        )

    return prepare_audio_for_stt(cleaned), True


def _load_prompt_terms() -> list[str]:
    """Load bounded, deduplicated meeting vocabulary for Whisper hints."""
    from src.services.punctuation import load_glossary

    terms: list[str] = []
    seen: set[str] = set()
    used_chars = 0
    for raw in load_glossary():
        term = " ".join(raw.strip().split())
        key = term.casefold()
        if not term or key in seen:
            continue
        extra = len(term) + (2 if terms else 0)
        if len(terms) >= MAX_GLOSSARY_TERMS or used_chars + extra > MAX_GLOSSARY_CHARS:
            break
        terms.append(term)
        seen.add(key)
        used_chars += extra
    return terms


def _build_initial_prompt(*, include_glossary: bool = True) -> str:
    """Build transcript-style context, not an instruction that may be hallucinated."""
    if not include_glossary:
        return MEETING_INITIAL_PROMPT
    terms = _load_prompt_terms()
    if not terms:
        return MEETING_INITIAL_PROMPT
    return f"{MEETING_INITIAL_PROMPT} Tên riêng và thuật ngữ: {', '.join(terms)}."


def _build_hotwords(*, enabled: bool = True) -> str | None:
    """Return domain vocabulary without inventing a universal industry word list."""
    if not enabled:
        return None
    terms = _load_prompt_terms()
    return ", ".join(terms) if terms else None


def sanitize_hotwords(value: str | None) -> str | None:
    """Bound and deduplicate user-provided model hints before inference."""
    if not value:
        return None
    terms: list[str] = []
    seen: set[str] = set()
    used_chars = 0
    for raw in re.split(r"[,;\n]+", value):
        term = " ".join(raw.strip().split())
        key = term.casefold()
        if not term or key in seen:
            continue
        extra = len(term) + (2 if terms else 0)
        if len(terms) >= MAX_GLOSSARY_TERMS or used_chars + extra > MAX_GLOSSARY_CHARS:
            break
        terms.append(term)
        seen.add(key)
        used_chars += extra
    return ", ".join(terms) if terms else None


def _combined_hotwords(*, include_glossary: bool, runtime: str | None) -> str | None:
    parts = [
        value
        for value in (
            _build_hotwords(enabled=include_glossary),
            sanitize_hotwords(runtime),
        )
        if value
    ]
    return sanitize_hotwords(", ".join(parts)) if parts else None


def _infer_audio_hotwords(
    model: WhisperModel,
    audio: np.ndarray,
    *,
    language: str | None,
    existing: str | None,
) -> str | None:
    """Nghe nhanh phần đầu audio để tự chọn ngữ cảnh, không dựa vào tên file."""
    duration = len(audio) / SAMPLE_RATE
    if duration < AUTO_CONTEXT_MIN_AUDIO_SECONDS:
        return sanitize_hotwords(existing)

    probe = audio[: int(AUTO_CONTEXT_SECONDS * SAMPLE_RATE)]
    try:
        segments, _ = _transcribe_or_cpu_fallback(
            model,
            probe,
            language=language,
            vad_filter=True,
            vad_parameters=dict(MEETING_VAD_PARAMETERS),
            beam_size=1,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.5,
            word_timestamps=False,
            initial_prompt=MEETING_INITIAL_PROMPT,
            hotwords=sanitize_hotwords(existing),
        )
    except Exception as exc:
        print(f"Không dò được ngữ cảnh audio ({exc}); tiếp tục STT bình thường...")
        return sanitize_hotwords(existing)
    probe_text = " ".join(
        (getattr(segment, "text", "") or "").strip()
        for segment in segments
        if (getattr(segment, "text", "") or "").strip()
    )
    if not probe_text:
        return sanitize_hotwords(existing)

    from src.services.meeting_lexicon import resolve_meeting_hotwords

    return resolve_meeting_hotwords(context_text=probe_text, explicit=existing)


def transcribe_audio_with_segments(
    audio_path: str,
    language: str | None = None,
    denoise: str | bool | None = None,
) -> tuple[TranscriptionResult, list[TranscriptionSegment]]:
    """STT + danh sách đoạn có start_ms/end_ms phục vụ meeting transcript."""
    from faster_whisper.audio import decode_audio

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
        audio = prepare_audio_for_stt(audio)
        apply_denoise = False
    else:
        audio, apply_denoise = clean_audio(audio, force=(denoise == "on"))

    model = get_whisper_model()
    raw_segments, info = _transcribe_or_cpu_fallback(
        model,
        audio,
        language=language,
        vad_filter=True,
        vad_parameters=dict(MEETING_VAD_PARAMETERS),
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
    hotwords: str | None = None,
) -> TranscriptionResult:
    """Chuyển file audio (mp3/wav/m4a/...) thành text.

    Args:
        audio_path: đường dẫn file audio.
        language: mã ngôn ngữ (vd "vi", "en"). None = lấy theo config.
        denoise: "auto" | "on"/True | "off"/False. None = lấy theo config.
    """
    from faster_whisper.audio import decode_audio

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
        audio = prepare_audio_for_stt(audio)
        apply_denoise = False
    else:
        audio, apply_denoise = clean_audio(audio, force=(denoise == "on"))

    model = get_whisper_model()
    runtime_hotwords = _infer_audio_hotwords(
        model,
        audio,
        language=language,
        existing=hotwords,
    )
    model = get_whisper_model()
    segments, info = _transcribe_or_cpu_fallback(
        model,
        audio,
        language=language,
        vad_filter=True,
        vad_parameters=dict(MEETING_VAD_PARAMETERS),
        beam_size=settings.whisper_beam_size,
        temperature=0.0,
        condition_on_previous_text=False,  # nhanh hơn, giảm lỗi lan theo đoạn trước
        no_speech_threshold=0.5,
        word_timestamps=True,
        initial_prompt=_build_initial_prompt(),
        hotwords=_combined_hotwords(include_glossary=True, runtime=runtime_hotwords),
    )
    seg_list = _collect_segments(segments, audio_duration=duration)
    text = " ".join(s.text for s in seg_list).strip()
    return TranscriptionResult(
        text=text,
        language=info.language,
        duration=duration,
        denoised=apply_denoise,
        segments=seg_list,
    )


def collect_timed_words(segments) -> list[TimedWord]:
    """Lấy word-level timestamps + confidence (`w.probability`) từ output faster-whisper."""
    out: list[TimedWord] = []
    for segment in segments:
        if not segment_is_reliable(segment):
            continue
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
        # fallback: cả segment coi như 1 khối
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
    use_glossary_prompt: bool = True,
    hotwords: str | None = None,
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

    if settings.whisper_denoise == "off":
        pcm = prepare_audio_for_stt(pcm)
    else:
        pcm, _ = clean_audio(pcm, force=settings.whisper_denoise == "on")

    prompt = _build_initial_prompt(include_glossary=use_glossary_prompt)
    model = get_whisper_model()
    runtime_hotwords = _infer_audio_hotwords(
        model,
        pcm,
        language=language,
        existing=hotwords,
    )
    model = get_whisper_model()
    segments, _info = _transcribe_or_cpu_fallback(
        model,
        pcm,
        language=language,
        vad_filter=vad_filter,
        vad_parameters=dict(MEETING_VAD_PARAMETERS),
        beam_size=beam_size if beam_size is not None else settings.whisper_beam_size,
        temperature=0.0,
        condition_on_previous_text=False,
        no_speech_threshold=0.5,
        compression_ratio_threshold=2.4,
        word_timestamps=True,
        initial_prompt=prompt,
        hotwords=_combined_hotwords(
            include_glossary=use_glossary_prompt,
            runtime=runtime_hotwords,
        ),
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
    text = clean_transcript_text(" ".join(w.text for w in words))
    if not text:
        text = clean_transcript_text(
            " ".join(
                (s.text or "").strip()
                for s in raw
                if segment_is_reliable(s) and (s.text or "").strip()
            )
        )
    return words, text, duration


def _collect_segments(segments, audio_duration: float | None = None) -> list[TranscriptSegment]:
    """Gom segment Whisper → [{text, start, duration}], sửa timestamp lỗi nếu cần."""
    raw = list(segments)
    starts: list[float] = []
    ends: list[float] = []
    texts: list[str] = []

    for segment in raw:
        if not segment_is_reliable(segment):
            continue
        text = clean_transcript_text(segment.text)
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

    pcm = prepare_audio_for_stt(pcm)
    prompt = _build_initial_prompt(include_glossary=use_glossary_prompt)
    model = get_whisper_model()
    segments, info = _transcribe_or_cpu_fallback(
        model,
        pcm,
        language=language,
        vad_filter=True,
        vad_parameters=dict(MEETING_VAD_PARAMETERS),
        beam_size=beam_size if beam_size is not None else settings.whisper_beam_size,
        temperature=0.0,
        condition_on_previous_text=False,
        no_speech_threshold=0.65,
        compression_ratio_threshold=2.2,
        word_timestamps=True,
        initial_prompt=prompt,
        hotwords=_build_hotwords(enabled=use_glossary_prompt),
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
