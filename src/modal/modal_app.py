"""PhoWhisper (GPU) + sherpa diarization (CPU) trên Modal — pipeline voice đầy đủ.

    modal deploy modal_app.py
    modal run modal_app.py --audio data/mock/hop.mp3

Độc lập với `src/`: image chỉ cần faster-whisper + sherpa-onnx + numpy.
"""

from __future__ import annotations

import os
import tarfile
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import noisereduce as nr
import numpy as np
from scipy.signal import butter, sosfilt

import modal

CUDA_IMAGE = "nvidia/cuda:12.6.2-cudnn-runtime-ubuntu22.04"
VI_MODEL = "diepho/PhoWhisper-medium-ct2"
EN_MODEL = "Systran/faster-whisper-medium"
# Backward-compatible alias used by local tooling/tests.
MODEL = VI_MODEL
GPU = os.environ.get("P034_GPU", "T4")
# Batched: gom nhiều cửa sổ VAD decode cùng lúc trên GPU. 0 = tắt (tuần tự, như cũ).
# Đo doc 19 §4: b=16 nhanh hơn 1,59x trên file 28 phút, WER lệch +0,39đ.
#
# LƯU Ý: biến này đọc ở top-level, chạy cả ở máy deploy LẪN trong container Modal.
# Muốn container thấy được thì phải bơm qua image.env() bên dưới — đặt env ở máy
# deploy KHÔNG tự truyền sang container.
STT_BATCH_SIZE = int(os.environ.get("P034_STT_BATCH", "0"))
SAMPLE_RATE = 16000
TARGET_SPEECH_RMS_DB = -20.0
MAX_STT_GAIN_DB = 12.0
MAX_STT_ATTENUATION_DB = 6.0
PEAK_CEILING_DB = -1.0
NOISE_FLOOR_THRESHOLD_DB = -38.0
# ĐÃ THỬ bật khử nhiễu theo SNR và PHẢI HOÀN NGUYÊN (2026-08-18).
#
# Lý do thử: ngưỡng nền tuyệt đối bỏ sót file thu xa micro — cả giọng lẫn nền đều nhỏ
# nên nền lọt xuống dưới -38, khử nhiễu không chạy dù SNR chỉ 15,8 dB:
#   hop_28p (thu xa)  nền -46,3  SNR 15,8  -> KHÔNG khử  <- file tệ nhất, bị bỏ qua
#   test1-10 (studio) nền -55..-108  SNR 38-92 -> không khử  <- đúng
#
# Đo thật trên đoạn 3 phút của file họp, bật khử nhiễu khi SNR < 22:
#   không khử: "Vâng thì nghề nào đó đánh giá cả một nghề nào đó tôn trọng hơn..."
#   CÓ khử   : "Vợ thì đề ca người nào đó đánh giá càng một người nào đó..."
#
# Bản khử nhiễu MẤT từ hợp lệ (nghề, vâng, khiến, chọn, toàn) và THÊM từ vô nghĩa
# (cháng, lõng, trĩnh). Cùng kết luận với phép đo khuếch đại: can thiệp mạnh vào audio
# SNR thấp làm méo tăng chứ không cứu được thông tin đã mất lúc thu.
#
# Giữ `estimate_snr_db` để chẩn đoán, KHÔNG dùng cho quyết định khử nhiễu.
SPEECH_LOW_HZ = 80
SPEECH_HIGH_HZ = 7600
MEETING_VAD_PARAMETERS = {
    "threshold": 0.45,
    "neg_threshold": 0.35,
    "min_speech_duration_ms": 200,
    # Meeting speakers often soften the first/last consonant around a pause.
    # Keep more context around each Silero speech window; faster-whisper merges
    # padding in short gaps, so timestamps stay monotonic without duplicate text.
    "min_silence_duration_ms": 700,
    "speech_pad_ms": 500,
}
MEETING_INITIAL_PROMPT = (
    "Biên bản cuộc họp tiếng Việt đa ngành, có thể xen thuật ngữ tiếng Anh; "
    "ghi nguyên văn tên người, tổ chức, địa danh, tên sản phẩm, chữ viết tắt và cách viết "
    "Latin của thuật ngữ như REST API, database, machine learning, KPI. "
    "Cách ghi số: ngày 14/8/2026, lúc 9:30, "
    "57,8 km, 29.586 tỷ đồng, 99%, gói J3-1, XL-NG51, quốc lộ 51."
)
ENGLISH_MEETING_INITIAL_PROMPT = (
    "English meeting transcript; preserve names, organizations, product names, "
    "technical terms, acronyms, dates, times, measurements, currencies, percentages, "
    "and identifiers exactly as spoken. Use normal punctuation and Arabic numerals."
)
ENGLISH_LANGUAGE_THRESHOLD = 0.55
LANGUAGE_ROUTE_WINDOW_S = 15.0
# Phần trăm thanh tiến độ dành cho bước dò ngôn ngữ. Đo thật trên file 28 phút:
# dò ~7 phút, transcribe ~5 phút -> dò chiếm khoảng 58%. Lấy 55% cho sát thực tế;
# lệch chút không sao, cái chính là thanh KHÔNG đứng im suốt bước dò.
PT_DO_NGON_NGU = 55
LANGUAGE_ROUTE_CONTEXT_S = 0.8
LANGUAGE_ROUTE_THRESHOLD = 0.70
# Prompt song ngữ PHẢI mang theo đúng ví dụ định dạng số của bản tiếng Việt.
# Bản cũ chỉ nói "numbers" chung chung -> Whisper đọc số thành chữ
# ("2026" -> "hai nghìn không trăm hai mươi sáu", "371 tỷ" -> "ba trăm bảy mươi mốt tỷ"),
# làm WER production vọt 7,00% -> 16,96%. Với biên bản họp, con số là thông tin cốt lõi.
BILINGUAL_MEETING_INITIAL_PROMPT = (
    "Biên bản cuộc họp tiếng Việt có xen tiếng Anh. Giữ nguyên ngôn ngữ được nói; "
    "ghi nguyên văn tên người, tổ chức, địa danh, tên sản phẩm, chữ viết tắt và cách viết "
    "Latin của thuật ngữ như REST API, database, machine learning, KPI, CEO, FDI. "
    "Cách ghi số: ngày 14/8/2026, lúc 9:30, "
    "57,8 km, 29.586 tỷ đồng, 99%, gói J3-1, XL-NG51, quốc lộ 51."
)
RECOVERY_BEAM_SIZE = 8
RECOVERY_CONTEXT_S = 0.8
RECOVERY_MIN_GAP_S = 1.4
RECOVERY_MAX_WORD_DURATION_S = 1.5
RECOVERY_LONG_WORD_CORE_PAD_S = 1.5
RECOVERY_MAX_INTERVAL_S = 30.0
RECOVERY_MAX_INTERVALS = 6
RECOVERY_MAX_TOTAL_S = 60.0
AUTO_CONTEXT_SECONDS = 30.0
DIAR_DIR = "/models/diarization"
SEG_MODEL = f"{DIAR_DIR}/sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
EMB_MODEL = f"{DIAR_DIR}/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
SEG_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
)
EMB_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
)

# Ngưỡng gộp cụm embedding: thấp -> tách một người thành nhiều, cao -> dồn nhiều người
# làm một. Đo thật hai chiều (2026-08-17), quét 0,60-0,90 trên hai file có đáp án biết trước:
#
#   ngưỡng | bài giảng 1 người | hội thoại 4 người
#   -------|-------------------|-------------------
#   0,72   | 2  TÁCH THỪA      | 4  đúng
#   0,78   | 1  đúng           | 4  đúng
#   0,84   | 1  đúng           | 4  đúng
#   0,90   | 1  đúng           | 3  GỘP NHẦM
#
# Khoảng đúng cả hai chiều là 0,78-0,84; chọn 0,80 cho cách đều hai biên hỏng.
# Mức 0,72 cũ nằm ngoài khoảng, sinh ra một "người thứ hai" không có thật trên biên bản.
DIAR_CLUSTER_THRESHOLD = 0.80

# Số luồng ONNX cho diarization. Xem bảng đo trong `nap()` — 16 cho wall-time thấp nhất
# khi chạy song song với STT, dù cpu=8.0. Không phải lỗi đánh máy: đo thật, không suy luận.
DIAR_NUM_THREADS = 16

# Model embedding: ĐÃ ĐO và GIỮ NGUYÊN bản hiện tại (2026-08-17).
#
# Tên file có đuôi `zh-cn` nên trông như chọn sai cho dự án tiếng Việt. Đã thử thay bằng
# 3 bản VoxCeleb (Anh/đa ngôn ngữ), đều NHỎ hơn, quét 6 mức ngưỡng × 2 file có đáp án:
#
#   model                     cỡ      ngưỡng đúng cả hai chiều
#   ------------------------- ------- ------------------------
#   eres2net zh-cn (hiện tại) 37,8 MB  0,78 và 0,84       <- GIỮ
#   campplus_sv_en_voxceleb   28,2 MB  không có
#   wespeaker_CAM++_LM        27,9 MB  không có
#   wespeaker_resnet34_LM     25,3 MB  không có
#
# Cả 3 bản VoxCeleb dồn hội thoại 4 người xuống 1-2 ở MỌI ngưỡng. `wespeaker_resnet34`
# trông đẹp trên file 1 người (đúng ở cả 6 mức) nhưng chỉ vì nó gộp mọi thứ — nhìn một
# chiều là chọn nhầm đúng bản tệ nhất. Chi tiết: docs/architecture/17.
#
# Dict giữ lại để đo lại khi có file họp thật nhiều người; production luôn dùng EMB_MODEL.
EMB_UNG_VIEN: dict[str, str] = {
    "zh": "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",  # production
    "campp_vox": "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
    "wesp_campp": "wespeaker_en_voxceleb_CAM++_LM.onnx",
    "wesp_resnet34": "wespeaker_en_voxceleb_resnet34_LM.onnx",
}
EMB_BASE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models"
)


def duong_dan_emb(ten: str) -> str:
    """Đường dẫn model embedding theo tên ngắn; tên lạ thì rơi về bản production."""
    return f"{DIAR_DIR}/{EMB_UNG_VIEN.get(ten, EMB_UNG_VIEN['zh'])}"


def _tai_whisper() -> None:
    from faster_whisper import WhisperModel

    WhisperModel(VI_MODEL, device="cpu", compute_type="int8")
    WhisperModel(EN_MODEL, device="cpu", compute_type="int8")


def _tai_diarization() -> None:
    out = Path(DIAR_DIR)
    out.mkdir(parents=True, exist_ok=True)
    # Tải cả các ứng viên để so được model mà không phải build lại image. Tổng thêm
    # ~80 MB, nằm trong image Modal chứ không vào repo.
    for ten_file in EMB_UNG_VIEN.values():
        dich = out / ten_file
        if not dich.is_file():
            urllib.request.urlretrieve(f"{EMB_BASE_URL}/{ten_file}", dich)
    seg = Path(SEG_MODEL)
    if not seg.is_file():
        archive = out / "seg.tar.bz2"
        urllib.request.urlretrieve(SEG_URL, archive)
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(out)
        archive.unlink(missing_ok=True)


# Bước tải PhoWhisper PHẢI đăng nhập HuggingFace. Tải ẩn danh từ IP builder của Modal bị HF
# trả 429 "maximum queue size reached" lặp lại (không phải nhiễu tạm thời — thử lại nhiều lần
# vẫn hỏng), làm build image chết ngay ở `_tai_whisper`. `_tai_diarization` tải thẳng từ URL
# sherpa-onnx nên không cần token.
#
# Secret `huggingface` (khoá HF_TOKEN) phải tồn tại trong workspace đang deploy — tạo một lần:
#     MODAL_PROFILE=<workspace> modal secret create huggingface HF_TOKEN=<token>
HF_SECRET = modal.Secret.from_name("huggingface")

image = (
    modal.Image.from_registry(CUDA_IMAGE, add_python="3.11")
    .pip_install(
        "faster-whisper>=1.2.1",
        "sherpa-onnx>=1.10.0",
        "noisereduce>=3.0.3",
        "numpy",
        "scipy",
    )
    .run_function(_tai_whisper, secrets=[HF_SECRET])
    .run_function(_tai_diarization)
)

# Tên app đổi theo GPU để bản đo (L4) không đè lên bản production (T4).
# Không đặt P034_GPU -> "p034-stt-gpu" + T4, đúng như cũ.
APP_NAME = "p034-stt-gpu" if GPU == "T4" else f"p034-stt-gpu-{GPU.lower()}"
# Bơm cấu hình xuống container: không có dòng này thì container luôn thấy mặc định.
image = image.env({"P034_STT_BATCH": str(STT_BATCH_SIZE)})
app = modal.App(APP_NAME, image=image)

# Kênh báo tiến độ cho diarization.
#
# VÌ SAO PHẢI ĐI ĐƯỜNG VÒNG QUA Dict THAY VÌ GENERATOR:
# `DiarizeCPU.chay` được gọi bằng `.spawn()` (xem `stt_modal._split_execution`) để cancel API
# dừng được đúng input GPU đang chạy — một `.remote_gen()` không có handle nào để huỷ như
# thế. Nhưng `.spawn()` thì chỉ trả về đúng một kết quả cuối, không có chỗ nhét tiến độ.
#
# Dict là kênh THỨ HAI, chạy song song: worker ghi phần trăm vào đây, còn client đọc ra ngay
# trong vòng lặp chờ-huỷ nó vốn đã chạy mỗi giây. Nhờ vậy giữ được CẢ hai thứ, thay vì phải
# đổi tiến độ lấy khả năng huỷ.
#
# Trước thay đổi này thanh "Tách người nói" chỉ có đúng hai giá trị 1% và 100%: con số 1 là
# hằng số viết cứng ở client, không phải số đo. Với file 15 phút nó đứng im ~5 phút rồi nhảy
# thẳng lên xong — nhìn không khác gì treo.
DIAR_PROGRESS_DICT = "p034-diarize-progress"
diar_progress = modal.Dict.from_name(DIAR_PROGRESS_DICT, create_if_missing=True)


def _sanitize_pcm(audio: np.ndarray) -> np.ndarray:
    """Create stable 16 kHz mono PCM while preserving sample positions."""
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1).copy()
    if pcm.size == 0:
        return pcm
    np.nan_to_num(pcm, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    pcm -= float(np.mean(pcm, dtype=np.float64))
    return pcm


def _limit_peak(audio: np.ndarray) -> np.ndarray:
    """Prevent clipping without changing quiet recordings or speaker colour."""
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1).copy()
    if pcm.size == 0:
        return pcm
    ceiling = 10.0 ** (PEAK_CEILING_DB / 20.0)
    peak = float(np.max(np.abs(pcm)))
    if peak > ceiling:
        pcm *= ceiling / peak
    return pcm.astype(np.float32, copy=False)


def estimate_noise_floor_db(audio: np.ndarray) -> float:
    """Estimate noise from the quietest 10% of 50 ms frames."""
    frame_size = int(0.05 * SAMPLE_RATE)
    n_frames = len(audio) // frame_size
    if n_frames == 0:
        return -100.0
    frames = audio[: n_frames * frame_size].reshape(n_frames, frame_size)
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1, dtype=np.float64))
    noise_rms = float(np.percentile(frame_rms, 10))
    return 20.0 * np.log10(noise_rms + 1e-10)


def estimate_snr_db(audio: np.ndarray) -> float:
    """Khoảng cách giữa mức nói (p90) và mức nền (p10), theo dB.

    Dùng thay cho nền tuyệt đối khi quyết định có khử nhiễu: file thu xa micro có nền
    RẤT nhỏ (nên qua được ngưỡng nền) nhưng giọng cũng nhỏ tương ứng, SNR vẫn tệ.
    """
    frame_size = int(0.05 * SAMPLE_RATE)
    n_frames = len(audio) // frame_size
    if n_frames == 0:
        return 100.0
    frames = audio[: n_frames * frame_size].reshape(n_frames, frame_size)
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1, dtype=np.float64))
    nen = float(np.percentile(frame_rms, 10))
    noi = float(np.percentile(frame_rms, 90))
    return 20.0 * np.log10((noi + 1e-10) / (nen + 1e-10))


def detect_background_music(audio: np.ndarray) -> bool:
    """Detect persistent mid-band energy during otherwise quiet frames."""
    frame_size = int(0.05 * SAMPLE_RATE)
    n_frames = len(audio) // frame_size
    if n_frames < 8:
        return False
    frames = audio[: n_frames * frame_size].reshape(n_frames, frame_size)
    specs = np.abs(np.fft.rfft(frames * np.hanning(frame_size), axis=1))
    freqs = np.fft.rfftfreq(frame_size, d=1.0 / SAMPLE_RATE)
    band_energy = np.mean(specs[:, (freqs >= 200) & (freqs <= 2000)], axis=1)
    quiet = band_energy <= np.percentile(band_energy, 30)
    if np.count_nonzero(quiet) < 3:
        return False
    quiet_level = float(np.median(band_energy[quiet]))
    peak_level = float(np.percentile(band_energy, 90))
    return peak_level > 0.0 and quiet_level / (peak_level + 1e-10) > 0.25


def _bandpass_speech(audio: np.ndarray) -> np.ndarray:
    """Remove rumble and frequencies outside the useful speech band."""
    sos = butter(
        4,
        [SPEECH_LOW_HZ, SPEECH_HIGH_HZ],
        btype="bandpass",
        fs=SAMPLE_RATE,
        output="sos",
    )
    return sosfilt(sos, audio).astype(np.float32)


def _normalize_stt_level(audio: np.ndarray) -> np.ndarray:
    """Normalize active speech without using silent frames as the target."""
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1).copy()
    if pcm.size == 0:
        return pcm

    frame_size = max(1, int(0.05 * SAMPLE_RATE))
    n_frames = pcm.size // frame_size
    if n_frames:
        frames = pcm[: n_frames * frame_size].reshape(n_frames, frame_size)
        frame_rms = np.sqrt(np.mean(frames * frames, axis=1, dtype=np.float64))
        noise_rms = float(np.percentile(frame_rms, 20))
        active_floor = max(noise_rms * 2.0, 10 ** (-50.0 / 20.0))
        active = frame_rms[frame_rms >= active_floor]
        speech_rms = float(np.median(active)) if active.size else 0.0
        if speech_rms == 0.0:
            fallback = float(np.percentile(frame_rms, 70))
            if fallback >= 10 ** (-50.0 / 20.0):
                speech_rms = fallback
    else:
        speech_rms = float(np.sqrt(np.mean(pcm * pcm, dtype=np.float64)))

    if speech_rms > 1e-7:
        current_db = 20.0 * np.log10(speech_rms + 1e-12)
        gain_db = float(
            np.clip(
                TARGET_SPEECH_RMS_DB - current_db,
                -MAX_STT_ATTENUATION_DB,
                MAX_STT_GAIN_DB,
            )
        )
        pcm *= 10.0 ** (gain_db / 20.0)
    return _limit_peak(pcm)


def prepare_audio_for_stt(audio: np.ndarray) -> np.ndarray:
    """Conditionally clean noisy audio, then normalize it for PhoWhisper."""
    pcm = _sanitize_pcm(audio)
    if pcm.size == 0:
        return pcm

    noise_floor_db = estimate_noise_floor_db(pcm)
    has_music = detect_background_music(pcm)
    if noise_floor_db > NOISE_FLOOR_THRESHOLD_DB or has_music:
        pcm = _bandpass_speech(pcm)
        if has_music:
            pcm = nr.reduce_noise(
                y=pcm,
                sr=SAMPLE_RATE,
                stationary=True,
                prop_decrease=0.65,
                n_fft=2048,
            )
        else:
            pcm = nr.reduce_noise(
                y=pcm,
                sr=SAMPLE_RATE,
                stationary=False,
                prop_decrease=0.55,
            )
    return _normalize_stt_level(pcm)


def prepare_audio_for_diarization(audio: np.ndarray) -> np.ndarray:
    """Sanitize diarization PCM without denoising or loudness boosting."""
    return _limit_peak(_sanitize_pcm(audio))


def _segment_is_reliable(segment) -> bool:
    """Reject only segments carrying strong decoder-hallucination evidence."""
    no_speech = getattr(segment, "no_speech_prob", None)
    avg_logprob = getattr(segment, "avg_logprob", None)
    compression = getattr(segment, "compression_ratio", None)
    if compression is not None and float(compression) >= 2.8:
        return False
    if avg_logprob is not None and float(avg_logprob) <= -1.5:
        return False
    words = getattr(segment, "words", None) or []
    if len(words) >= 8:
        timed_words = [
            word
            for word in words
            if getattr(word, "start", None) is not None
            and getattr(word, "end", None) is not None
        ]
        if timed_words:
            duration = float(timed_words[-1].end) - float(timed_words[0].start)
        else:
            duration = float(getattr(segment, "end", 0.0)) - float(
                getattr(segment, "start", 0.0)
            )
        if 0.0 < duration and len(words) / duration >= 8.0:
            return False
    return not (
        no_speech is not None
        and avg_logprob is not None
        and float(no_speech) >= 0.75
        and float(avg_logprob) <= -0.8
    )


def _segment_is_usable_recovery(segment) -> bool:
    """Accept a second-pass segment unless it still has hard hallucination signs."""
    words = getattr(segment, "words", None) or []
    if not words:
        return False
    no_speech = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
    avg_logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
    compression = float(getattr(segment, "compression_ratio", 0.0) or 0.0)
    if no_speech >= 0.9 and avg_logprob <= -1.0:
        return False
    if avg_logprob <= -2.0 or compression >= 3.2:
        return False
    timed = [
        word
        for word in words
        if getattr(word, "start", None) is not None
        and getattr(word, "end", None) is not None
    ]
    if len(timed) >= 8:
        duration = float(timed[-1].end) - float(timed[0].start)
        if duration > 0 and len(timed) / duration >= 8.0:
            return False
    return True


def _speech_windows(audio: np.ndarray) -> list[tuple[float, float]]:
    """Return padded Silero speech windows on the original audio timeline."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    chunks = get_speech_timestamps(audio, VadOptions(**MEETING_VAD_PARAMETERS))
    return [
        (float(chunk["start"]) / SAMPLE_RATE, float(chunk["end"]) / SAMPLE_RATE)
        for chunk in chunks
    ]


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[list[float]] = []
    for start, end in sorted(intervals):
        if end - start < 0.3:
            continue
        if merged and start <= merged[-1][1] + 0.25:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _bounded_recovery_intervals(
    intervals: list[tuple[float, float]],
    audio_duration_s: float,
) -> list[tuple[float, float]]:
    bounded: list[tuple[float, float]] = []
    total = 0.0
    for raw_start, raw_end in _merge_intervals(intervals):
        start = max(0.0, raw_start)
        end = min(audio_duration_s, raw_end)
        while end - start > 0.3:
            part_end = min(end, start + RECOVERY_MAX_INTERVAL_S)
            duration = part_end - start
            if (
                len(bounded) >= RECOVERY_MAX_INTERVALS
                or total + duration > RECOVERY_MAX_TOTAL_S
            ):
                return bounded
            bounded.append((start, part_end))
            total += duration
            start = part_end
    return bounded


def _find_recovery_intervals(
    accepted_words: list[dict],
    rejected_segments: list,
    speech_windows: list[tuple[float, float]],
    audio_duration_s: float,
) -> list[tuple[float, float]]:
    """Find rejected spans and unexplained timestamp gaps inside detected speech."""
    intervals: list[tuple[float, float]] = []
    for segment in rejected_segments:
        start = float(getattr(segment, "start", 0.0) or 0.0)
        end = float(getattr(segment, "end", start) or start)
        no_speech = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
        if end > start and no_speech < 0.9:
            intervals.append((start, end))

    ordered_words = sorted(accepted_words, key=lambda word: float(word["start"]))
    for word in ordered_words:
        start = float(word["start"])
        end = float(word["end"])
        if end - start >= RECOVERY_MAX_WORD_DURATION_S:
            intervals.append(
                (
                    start - RECOVERY_LONG_WORD_CORE_PAD_S,
                    end + RECOVERY_LONG_WORD_CORE_PAD_S,
                )
            )

    for speech_start, speech_end in speech_windows:
        window_words = [
            word
            for word in ordered_words
            if float(word["end"]) > speech_start
            and float(word["start"]) < speech_end
        ]
        cursor = speech_start
        for word in window_words:
            word_start = max(speech_start, float(word["start"]))
            if word_start - cursor >= RECOVERY_MIN_GAP_S:
                intervals.append((cursor, word_start))
            cursor = max(cursor, min(speech_end, float(word["end"])))
        if speech_end - cursor >= RECOVERY_MIN_GAP_S:
            intervals.append((cursor, speech_end))

    return _bounded_recovery_intervals(intervals, audio_duration_s)


def _merge_word_dicts(primary: list[dict], recovered: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for word in sorted([*primary, *recovered], key=lambda item: (item["start"], item["end"])):
        text = str(word.get("text", "")).strip()
        if not text:
            continue
        duplicate = any(
            existing["text"].casefold() == text.casefold()
            and min(float(existing["end"]), float(word["end"]))
            > max(float(existing["start"]), float(word["start"]))
            for existing in merged[-3:]
        )
        if not duplicate:
            item = {
                "text": text,
                "start": float(word["start"]),
                "end": float(word["end"]),
            }
            # MỌI từ đều đi qua đây, nên bỏ sót `probability` ở chỗ này là mất xác suất của
            # toàn bộ transcript — `_do_tin_cay_toi_thieu` trả None, `confidence` của mọi
            # turn = None, và màn HITL báo "không có metadata độ tin cậy STT" nên không chấm
            # được đoạn nào. Đo thật 28/08/2026: 201/201 từ mất xác suất vì dòng thiếu này.
            if word.get("probability") is not None:
                item["probability"] = float(word["probability"])
            if word.get("language"):
                item["language"] = word["language"]
            if word.get("probability") is not None:
                item["probability"] = float(word["probability"])
            merged.append(item)
    return merged


def _speaker_at(t: float, segs: list[dict]) -> str | None:
    for s in segs:
        if s["start"] <= t < s["end"]:
            return s["speaker"]
    return None


def _nearest_speaker(t: float, segs: list[dict]) -> str:
    if not segs:
        return "SPEAKER_00"
    best = segs[0]
    best_d = abs(t - (best["start"] + best["end"]) / 2)
    for s in segs:
        if t < s["start"]:
            d = s["start"] - t
        elif t >= s["end"]:
            d = t - s["end"]
        else:
            return s["speaker"]
        if d < best_d:
            best_d = d
            best = s
    return best["speaker"]


def _do_tin_cay_toi_thieu(buf: list[dict]) -> float | None:
    """Nhỏ nhất trong các `probability` của từ đã gộp vào 1 turn — None nếu không có."""
    xac_suat = [w["probability"] for w in buf if w.get("probability") is not None]
    if not xac_suat:
        return None
    return min(xac_suat)


def _assign_turns(words: list[dict], diar: list[dict], merge_gap_s: float) -> list[dict]:
    if not words:
        return []
    labeled = []
    for w in words:
        mid = (float(w["start"]) + float(w["end"])) / 2
        sp = _speaker_at(mid, diar) or _nearest_speaker(mid, diar)
        labeled.append((sp, w))

    turns: list[dict] = []
    cur_sp, buf = labeled[0][0], [labeled[0][1]]
    cur_lang = str(labeled[0][1].get("language") or "")
    t0, t1 = float(labeled[0][1]["start"]), float(labeled[0][1]["end"])
    for sp, w in labeled[1:]:
        ws, we = float(w["start"]), float(w["end"])
        word_lang = str(w.get("language") or "")
        if sp == cur_sp and word_lang == cur_lang and (ws - t1) <= merge_gap_s:
            buf.append(w)
            t1 = max(t1, we)
            continue
        text = " ".join(x["text"] for x in buf if x["text"]).strip()
        if text:
            turns.append(
                {
                    "speaker": cur_sp,
                    "text": text,
                    "start": t0,
                    "duration": max(0.0, t1 - t0),
                    "confidence": _do_tin_cay_toi_thieu(buf),
                    "language": cur_lang,
                }
            )
        cur_sp, cur_lang, buf, t0, t1 = sp, word_lang, [w], ws, we
    text = " ".join(x["text"] for x in buf if x["text"]).strip()
    if text:
        turns.append(
            {
                "speaker": cur_sp,
                "text": text,
                "start": t0,
                "duration": max(0.0, t1 - t0),
                "confidence": _do_tin_cay_toi_thieu(buf),
                "language": cur_lang,
            }
        )
    return turns


def _merge_same(segs: list[dict], gap_s: float) -> list[dict]:
    if not segs:
        return []
    ordered = sorted(segs, key=lambda s: (s["start"], s["end"]))
    out = [dict(ordered[0])]
    for s in ordered[1:]:
        last = out[-1]
        if s["speaker"] == last["speaker"] and s["start"] - last["end"] <= gap_s:
            last["end"] = max(last["end"], s["end"])
        else:
            out.append(dict(s))
    return out


def _tach_doan_ngan(
    segs: list[dict],
    audio,
    extractor,
    nguong_ngan_s: float,
    nguong_khac_biet: float,
) -> tuple[list[dict], list[dict]]:
    """Gán lại nhãn cho đoạn ngắn bằng cách so với embedding TRUNG BÌNH của từng cụm.

    ⚠️ CHỈ DÙNG ĐỂ ĐO — production KHÔNG gọi hàm này. Đã đo và kết luận không dùng được
    (doc 17 §7): bước gán lại chạy đúng (tìm ra người phát biểu ngắn, file test ra đúng 4
    speaker), nhưng khoảng cách embedding của "người thật nói ngắn" (0,624-0,630) nằm
    TRỌN trong dải của "đoạn nhiễu ở file một người" (0,618-0,922) — không ngưỡng nào tách
    được hai loại đó. Giữ hàm lại để đo lại nếu sau này đổi model embedding.

    Vấn đề đang sửa (đo thật, doc 17 §7): sherpa cắt đúng đoạn của người phát biểu ngắn
    nhưng gán nhầm sang người nói liền kề — câu "Tôi nhất trí ạ" bị dán vào lượt người
    khác, thư ký ghi sai người phát biểu.

    Cách làm: các đoạn DÀI (đủ tin cậy) dựng nên embedding đại diện cho từng cụm. Với mỗi
    đoạn ngắn, tính lại khoảng cách tới TẤT CẢ cụm thay vì nhận nhãn sherpa gán. Nếu đoạn
    ngắn xa MỌI cụm (khoảng cách nhỏ nhất vẫn > `nguong_khac_biet`) thì đó là dấu hiệu
    người chưa có trong danh sách -> tách thành cụm mới.

    Chỉ đụng đoạn ngắn; đoạn dài giữ nguyên nhãn sherpa. Trả về (segs mới, nhật ký) —
    nhật ký để đo, không dùng trong production.
    """
    import numpy as np

    if not segs or extractor is None:
        return segs, []

    dai = [s for s in segs if s["end"] - s["start"] >= nguong_ngan_s]
    ngan = [s for s in segs if s["end"] - s["start"] < nguong_ngan_s]
    if not ngan or not dai:
        return segs, []

    def _emb(s: dict):
        i0 = max(0, int(s["start"] * SAMPLE_RATE))
        i1 = min(len(audio), int(s["end"] * SAMPLE_RATE))
        if i1 - i0 < int(0.2 * SAMPLE_RATE):
            return None
        luong = extractor.create_stream()
        luong.accept_waveform(sample_rate=SAMPLE_RATE, waveform=audio[i0:i1])
        luong.input_finished()
        if not extractor.is_ready(luong):
            return None
        v = np.asarray(extractor.compute(luong), dtype=np.float32)
        chuan = float(np.linalg.norm(v))
        return v / chuan if chuan > 0 else None

    # Embedding đại diện mỗi cụm = trung bình các đoạn dài của cụm đó.
    tam: dict[str, list] = {}
    for s in dai:
        v = _emb(s)
        if v is not None:
            tam.setdefault(s["speaker"], []).append(v)
    dai_dien = {}
    for sp, ds in tam.items():
        m = np.mean(np.stack(ds), axis=0)
        chuan = float(np.linalg.norm(m))
        if chuan > 0:
            dai_dien[sp] = m / chuan
    if not dai_dien:
        return segs, []

    nhat_ky: list[dict] = []
    ra: list[dict] = []
    # Đoạn xa MỌI cụm được gom dần vào các cụm mới: đoạn thứ hai của cùng một người phải
    # về chung nhãn với đoạn thứ nhất, nếu không một người nói hai câu ngắn sẽ thành hai
    # "người mới" — đúng lỗi bản đầu tiên mắc phải khi đo.
    cum_moi: list[tuple[str, np.ndarray]] = []
    for s in segs:
        if s["end"] - s["start"] >= nguong_ngan_s:
            ra.append(s)
            continue
        v = _emb(s)
        if v is None:
            ra.append(s)
            continue
        # Cosine distance = 1 - similarity, cả hai vector đã chuẩn hoá.
        kc = {sp: 1.0 - float(np.dot(v, u)) for sp, u in dai_dien.items()}
        gan_nhat = min(kc, key=kc.get)
        if kc[gan_nhat] <= nguong_khac_biet:
            nhan = gan_nhat
        else:
            # So tiếp với các cụm mới đã tạo trước đó trong chính vòng này.
            nhan = ""
            for ten_moi, u in cum_moi:
                if 1.0 - float(np.dot(v, u)) <= nguong_khac_biet:
                    nhan = ten_moi
                    break
            if not nhan:
                nhan = f"SPEAKER_NEW{len(cum_moi) + 1:02d}"
                cum_moi.append((nhan, v))
        nhat_ky.append(
            {
                "start": s["start"],
                "sherpa_gan": s["speaker"],
                "gan_lai": nhan,
                "khoang_cach": {k: round(v2, 3) for k, v2 in sorted(kc.items())},
            }
        )
        ra.append({**s, "speaker": nhan})
    return ra, nhat_ky


def _prune_short(segs: list[dict], min_sec: float, min_ratio: float, gap_s: float) -> list[dict]:
    if not segs or (min_sec <= 0 and min_ratio <= 0):
        return segs
    dur: dict[str, float] = {}
    for s in segs:
        dur[s["speaker"]] = dur.get(s["speaker"], 0.0) + max(0.0, s["end"] - s["start"])
    total = sum(dur.values()) or 1.0
    floor = max(min_sec, total * min_ratio)
    keep = {sp for sp, d in dur.items() if d >= floor}
    if not keep:
        keep = {max(dur, key=dur.get)}
    if len(keep) == len(dur):
        return _renumber(segs)

    remapped = []
    for i, s in enumerate(segs):
        if s["speaker"] in keep:
            remapped.append(dict(s))
            continue
        prev = next((x for x in reversed(remapped) if x["speaker"] in keep), None)
        nxt = next((x for x in segs[i + 1 :] if x["speaker"] in keep), None)
        if prev and nxt:
            target = (
                prev["speaker"]
                if (s["start"] - prev["end"]) <= (nxt["start"] - s["end"])
                else nxt["speaker"]
            )
        elif prev:
            target = prev["speaker"]
        elif nxt:
            target = nxt["speaker"]
        else:
            target = next(iter(keep))
        remapped.append({"speaker": target, "start": s["start"], "end": s["end"]})
    return _renumber(_merge_same(remapped, gap_s))


def _renumber(segs: list[dict]) -> list[dict]:
    order: dict[str, str] = {}
    out = []
    for s in segs:
        if s["speaker"] not in order:
            order[s["speaker"]] = f"SPEAKER_{len(order):02d}"
        out.append(
            {
                "speaker": order[s["speaker"]],
                "start": s["start"],
                "end": s["end"],
            }
        )
    return out


# cpu=16.0: KHÔNG khai báo thì Modal chỉ cấp ~0,125 core, trong khi diarization xin
# nhiều luồng ONNX -> chúng giành nhau 1 core. Đo thật trên T4 (test8, 310s audio):
# thiếu cpu= -> 0,69x realtime; có cpu= -> 0,126x, tức nhanh hơn ~5,5 lần.
#
# NÂNG 8.0 -> 16.0 (2026-08-18) sau khi đo lại trong pipeline thật, file 14,6 phút:
#   cpu=8,0  + 16 luồng -> wall 187,8s
#   cpu=16,0 + 16 luồng -> wall 181,2s   <- chọn
#   cpu=16,0 + 24 luồng -> wall 183,1s   (thêm luồng không giúp nữa)
#
# So mốc cũ (cpu=8,0 + 8 luồng, wall 204,5s) thì nhanh hơn ~11%.
#
# LƯU Ý về nút cổ chai: sau khi diarization được cấp CPU đúng, nó KHÔNG còn là nút cổ
# chai — giờ STT mới là bên chậm hơn (181s vs 91s). Tài liệu 13 nói ngược lại vì viết
# trước bản sửa đó. Kết quả diarization KHÔNG đổi (1 người -> 1 speaker, 4 -> 4).
@app.cls(gpu=GPU, cpu=8.0, image=image, scaledown_window=300, timeout=7200)
class PhoWhisperGPU:
    @modal.enter()
    def nap(self) -> None:
        import sherpa_onnx
        from faster_whisper import WhisperModel

        t0 = time.perf_counter()
        self.model_vi = WhisperModel(
            VI_MODEL, device="cuda", compute_type="int8_float16"
        )
        self.model_en = WhisperModel(
            EN_MODEL, device="cuda", compute_type="int8_float16"
        )
        self.t_nap = time.perf_counter() - t0
        self.so_lan_goi = 0

        # num_threads=16 — SỬA từ 8 sau khi đo lại ĐÚNG BỐI CẢNH (2026-08-18).
        #
        # Lần đo trước chọn 8 vì đo diarization chạy MỘT MÌNH, rồi áp số đó vào pipeline
        # nơi nó chạy SONG SONG với STT. Đo lại trong pipeline thật (file 14,6 phút):
        #
        #   luồng |  stt_s | diarize_s |  wall_s
        #   ------|--------|-----------|--------
        #      2  |  303,4 |     213,5 |   303,4
        #      4  |  221,2 |     130,8 |   221,3
        #      8  |  204,4 |     114,2 |   204,5   <- mức cũ
        #     12  |  194,0 |     104,6 |   194,2
        #     16  |  187,5 |      98,7 |   187,8   <- chọn
        #
        # Ngược hẳn với "tranh chấp luồng làm chậm" ghi ở lần trước: càng nhiều luồng thì
        # CẢ HAI càng nhanh. Diarization xong sớm thì thôi giữ GIL, STT được chạy tự do
        # phần còn lại — luồng ít khiến diarization kéo dài và cản STT lâu hơn.
        #
        # Song song vẫn hơn tuần tự (187,8s vs ~212s) nên giữ kiến trúc. Nhưng hiệu suất
        # song song còn thấp: lý tưởng phải bằng max(113, 99) = 113s. STT một mình chỉ
        # 112,7s mà trong pipeline thành 187,5s — phần chênh do GIL, chưa xử lý được.
        #
        # Độ chính xác KHÔNG đổi: file 1 người -> 1 speaker, file 4 người -> 4 speaker ở
        # cả mức 8 và 16.
        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=SEG_MODEL
                ),
                num_threads=DIAR_NUM_THREADS,
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=EMB_MODEL,
                num_threads=DIAR_NUM_THREADS,
            ),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=-1, threshold=DIAR_CLUSTER_THRESHOLD
            ),
            min_duration_on=0.4,
            min_duration_off=0.6,
        )
        if not config.validate():
            raise RuntimeError("cấu hình diarization Modal không hợp lệ")
        self._diar_base = config

    @modal.method()
    def warmup(self) -> dict:
        """Load models before recording starts; no audio is accepted or stored."""
        return {"ready": True, "gpu": GPU, "model_load_s": self.t_nap}

    def _engine(
        self,
        num_speakers: int,
        threshold: float,
        emb_model: str = "",
        min_on: float = 0.4,
        min_off: float = 0.6,
        num_threads: int = 0,
    ):
        """Dựng engine diarization; `emb_model` rỗng = dùng model production.

        Tham số `emb_model`, `min_on`, `min_off` chỉ để ĐO (script trong .tmp), production
        dùng giá trị mặc định. Nạp một extractor embedding mất vài giây nên cache theo tên
        model, tránh nạp lại mỗi lần gọi khi quét nhiều mức trên cùng một model.
        """
        import sherpa_onnx

        n = num_speakers if num_speakers and num_speakers >= 1 else -1
        if emb_model:
            kho = getattr(self, "_emb_cache", None)
            if kho is None:
                kho = self._emb_cache = {}
            emb = kho.get(emb_model)
            if emb is None:
                emb = kho[emb_model] = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=duong_dan_emb(emb_model),
                    num_threads=8,
                )
        else:
            emb = self._diar_base.embedding

        seg = self._diar_base.segmentation
        if num_threads > 0:
            seg = sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=SEG_MODEL
                ),
                num_threads=num_threads,
            )
            emb = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=duong_dan_emb(emb_model) if emb_model else EMB_MODEL,
                num_threads=num_threads,
            )

        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=seg,
            embedding=emb,
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=n,
                threshold=threshold,
            ),
            min_duration_on=min_on,
            min_duration_off=min_off,
        )
        return sherpa_onnx.OfflineSpeakerDiarization(config)

    def _detect_language_regions(
        self, audio, fallback_language: str = "multi", on_pt=None
    ) -> list[dict]:
        """Classify the full timeline without trusting only the opening audio.

        `on_pt` nhận phần trăm 0-100 của RIÊNG bước dò này. Bước này gọi Whisper trên
        từng cửa sổ 15s dọc cả file (file 14,6 phút -> 59 lần gọi, ~15s tổng). Không nhiều
        nhưng trước đây không báo gì, nên thanh tiến độ đứng im rồi nhảy vọt.
        """
        from faster_whisper.vad import VadOptions

        duration = len(audio) / SAMPLE_RATE
        if duration <= 0:
            return []
        speech = _speech_windows(audio)
        blocks: list[dict] = []
        start = 0.0
        moc_pt = -1
        while start < duration:
            if on_pt:
                pt = min(99, int(start * 100 / duration))
                if pt > moc_pt:
                    moc_pt = pt
                    on_pt(pt)
            end = min(duration, start + LANGUAGE_ROUTE_WINDOW_S)
            has_speech = any(
                min(end, speech_end) - max(start, speech_start) >= 0.3
                for speech_start, speech_end in speech
            )
            detected = ""
            probability = 0.0
            language = None
            detection_error = ""
            if has_speech:
                sample_start = max(0, int(start * SAMPLE_RATE))
                sample_end = min(len(audio), int(end * SAMPLE_RATE))
                try:
                    detected, probability, _all_probabilities = (
                        self.model_en.detect_language(
                            audio[sample_start:sample_end],
                            vad_filter=True,
                            vad_parameters=VadOptions(**MEETING_VAD_PARAMETERS),
                            language_detection_threshold=LANGUAGE_ROUTE_THRESHOLD,
                        )
                    )
                except Exception as exc:
                    detected, probability = "", 0.0
                    detection_error = f"{type(exc).__name__}: {exc}"[:240]
                detected = str(detected or "").lower()
                probability = float(probability or 0.0)
                # "bilingual" là YÊU CẦU song ngữ của caller (họp tiếng Việt chêm tiếng
                # Anh), không phải giá trị dự phòng. Nếu vẫn ưu tiên `detected` thì khối
                # nào cũng ra "vi" (tiếng Việt luôn detect chắc chắn) và chế độ song ngữ
                # KHÔNG BAO GIỜ tới được `_chay_stt` — đúng lỗi đã gặp: đặt auto_multi mà
                # transcript y hệt chế độ vi thuần. Vẫn tách riêng vùng thật sự tiếng Anh.
                if fallback_language == "bilingual":
                    language = (
                        "en"
                        if detected == "en"
                        and probability >= LANGUAGE_ROUTE_THRESHOLD
                        else "multi"
                    )
                else:
                    language = (
                        detected
                        if detected in {"vi", "en"}
                        and probability >= LANGUAGE_ROUTE_THRESHOLD
                        else (
                            fallback_language
                            if fallback_language in {"vi", "en"}
                            else "multi"
                        )
                    )
            blocks.append(
                {
                    "start": start,
                    "end": end,
                    "language": language,
                    "detected_language": detected,
                    "probability": probability,
                    "has_speech": has_speech,
                    "detection_error": detection_error,
                }
            )
            start = end

        # Silence carries no language. Attach it to the nearest speech region so
        # pauses do not create extra model calls or artificial language switches.
        next_language = None
        for block in reversed(blocks):
            if block["language"] is not None:
                next_language = block["language"]
            elif next_language is not None:
                block["language"] = next_language
        previous_language = None
        for block in blocks:
            if block["language"] is None:
                block["language"] = previous_language or "multi"
            previous_language = block["language"]

        regions: list[dict] = []
        for block in blocks:
            if regions and regions[-1]["language"] == block["language"]:
                regions[-1]["end"] = block["end"]
                regions[-1]["blocks"].append(block)
            else:
                regions.append(
                    {
                        "start": block["start"],
                        "end": block["end"],
                        "language": block["language"],
                        "blocks": [block],
                    }
                )
        return regions

    def _probe_context(self, audio, hotwords: str) -> dict:
        """Nhận diện ngôn ngữ và giải mã nhanh phần đầu để suy ra ngữ cảnh."""
        duration = len(audio) / SAMPLE_RATE
        if duration <= 0:
            return {
                "text": "",
                "language": "vi",
                "detected_language": "vi",
                "language_probability": 0.0,
                "model": VI_MODEL,
                "audio_duration_s": duration,
                "probe_duration_s": 0.0,
            }
        probe = prepare_audio_for_stt(audio[: int(AUTO_CONTEXT_SECONDS * SAMPLE_RATE)])
        t0 = time.perf_counter()
        segments, info = self.model_en.transcribe(
            probe,
            language=None,
            vad_filter=True,
            vad_parameters=dict(MEETING_VAD_PARAMETERS),
            beam_size=1,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.5,
            word_timestamps=False,
            initial_prompt=None,
            hotwords=None,
        )
        text = " ".join((segment.text or "").strip() for segment in segments if (segment.text or "").strip())
        detected = str(getattr(info, "language", "") or "").lower()
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)
        language = (
            "en"
            if detected == "en" and probability >= ENGLISH_LANGUAGE_THRESHOLD
            else "vi"
        )
        return {
            "text": text,
            "language": language,
            "detected_language": detected,
            "language_probability": probability,
            "model": EN_MODEL if language == "en" else VI_MODEL,
            "audio_duration_s": duration,
            "probe_duration_s": time.perf_counter() - t0,
        }

    def _model_for_language(self, language: str):
        if language == "en":
            return self.model_en, ENGLISH_MEETING_INITIAL_PROMPT, "en", EN_MODEL
        if language == "multi":
            # PhoWhisper + language=None (tự nhận từng đoạn) + prompt song ngữ.
            # CỐ Ý dùng model_vi chứ KHÔNG phải model_en: họp ở đây là tiếng Việt có
            # chêm tiếng Anh, không phải hội thoại tiếng Anh. Whisper gốc giữ tên riêng
            # nước ngoài tốt hơn nhưng sai từ thuần Việt (test6: "nàng thơ"->"năng thơ",
            # "xuồng"->"xuống", WER 18,8% vs 7,6%) nên không dùng.
            #
            # LƯU Ý: production hiện KHÔNG đi vào nhánh này cho họp tiếng Việt — xem
            # `stt_modal._detect_audio_hotwords`. Chế độ song ngữ làm hỏng chuẩn hoá số
            # (BILINGUAL_MEETING_INITIAL_PROMPT thiếu hướng dẫn định dạng số) nên đã
            # hoàn nguyên về "vi". Nhánh này chỉ còn dùng khi caller yêu cầu rõ.
            return (
                self.model_vi,
                BILINGUAL_MEETING_INITIAL_PROMPT,
                None,
                VI_MODEL,
            )
        return self.model_vi, MEETING_INITIAL_PROMPT, "vi", VI_MODEL

    def _chay_stt_auto(
        self,
        audio,
        beam_size: int,
        hotwords: str,
        on_pt,
        fallback_language: str = "multi",
    ):
        """Route every language region independently and merge on the source timeline.

        Thanh tiến độ chia hai phần vì hai bước có chi phí rất khác nhau (đo trên file
        28 phút): dò ngôn ngữ ~7 phút, transcribe ~5 phút. Gộp làm một thì phần dò chiếm
        quá nửa thời gian mà không hiện gì.
          0  -> PT_DO_NGON_NGU : bước dò ngôn ngữ
          PT_DO_NGON_NGU -> 99 : bước transcribe
        """
        t0 = time.perf_counter()
        duration = len(audio) / SAMPLE_RATE
        prepared = prepare_audio_for_stt(audio)

        def _pt_do(pt: int) -> None:
            if on_pt:
                on_pt(int(pt * PT_DO_NGON_NGU / 100))

        regions = self._detect_language_regions(
            prepared, fallback_language, on_pt=_pt_do
        )
        if not regions:
            return [], duration, time.perf_counter() - t0, [], "multi", []

        def _pt_stt(pt: int) -> None:
            """Ánh xạ 0-100 của bước transcribe vào dải còn lại của thanh tổng."""
            if on_pt:
                on_pt(PT_DO_NGON_NGU + int(pt * (99 - PT_DO_NGON_NGU) / 100))

        route_languages = {str(region["language"]) for region in regions}
        if len(regions) == 1:
            words, _, _elapsed, recovery, resolved, _ = self._chay_stt(
                audio,
                beam_size,
                hotwords,
                _pt_stt,
                language=str(regions[0]["language"]),
            )
            return (
                words,
                duration,
                time.perf_counter() - t0,
                recovery,
                resolved,
                regions,
            )

        words: list[dict] = []
        recovery_debug: list[dict] = []
        for region in regions:
            core_start = float(region["start"])
            core_end = float(region["end"])
            slice_start = max(0.0, core_start - LANGUAGE_ROUTE_CONTEXT_S)
            slice_end = min(duration, core_end + LANGUAGE_ROUTE_CONTEXT_S)
            sample_start = int(slice_start * SAMPLE_RATE)
            sample_end = int(slice_end * SAMPLE_RATE)

            # Tiến độ TRONG một vùng: ánh xạ 0-100 của vùng vào đúng phần nó chiếm trên
            # trục thời gian gốc. Trước đây truyền None nên thanh chỉ nhích khi xong hẳn
            # một vùng — file ít vùng thì gần như đứng im suốt.
            def _pt_vung(pt: int, _s=core_start, _e=core_end) -> None:
                vi_tri = _s + (_e - _s) * pt / 100.0
                _pt_stt(min(100, int(vi_tri * 100 / duration)) if duration > 0 else 0)

            region_words, _, _, region_recovery, _, _ = self._chay_stt(
                audio[sample_start:sample_end],
                beam_size,
                hotwords,
                _pt_vung,
                language=str(region["language"]),
            )
            for word in region_words:
                shifted = {
                    "text": word["text"],
                    "start": slice_start + float(word["start"]),
                    "end": slice_start + float(word["end"]),
                    "language": region["language"],
                    # Nhánh chia-vùng-ngôn-ngữ (chỉ chạy khi file có >1 ngôn ngữ). Đo ngày
                    # 28/08/2026 cho thấy file một-ngôn-ngữ KHÔNG đi qua đây, nên đây không
                    # phải nguyên nhân của lỗi mất xác suất — giữ để nhánh này không tái lặp.
                    "probability": word.get("probability"),
                }
                midpoint = (shifted["start"] + shifted["end"]) / 2.0
                if core_start <= midpoint <= core_end:
                    words.append(shifted)
            for item in region_recovery:
                shifted_item = dict(item)
                if "start" in shifted_item:
                    shifted_item["start"] = round(
                        slice_start + float(shifted_item["start"]), 3
                    )
                if "end" in shifted_item:
                    shifted_item["end"] = round(
                        slice_start + float(shifted_item["end"]), 3
                    )
                shifted_item["language"] = region["language"]
                recovery_debug.append(shifted_item)
            if duration > 0:
                _pt_stt(min(100, int(core_end * 100 / duration)))

        resolved = next(iter(route_languages)) if len(route_languages) == 1 else "mixed"
        return (
            _merge_word_dicts(words, []),
            duration,
            time.perf_counter() - t0,
            recovery_debug,
            resolved,
            regions,
        )

    def _chay_stt(
        self, audio, beam_size: int, hotwords: str, on_pt, language: str = "vi"
    ):
        if language == "auto" or language.startswith("auto_"):
            fallback_language = language.removeprefix("auto_")
            if fallback_language == "auto":
                fallback_language = "multi"
            return self._chay_stt_auto(
                audio,
                beam_size,
                hotwords,
                on_pt,
                fallback_language=fallback_language,
            )
        t0 = time.perf_counter()
        stt_audio = prepare_audio_for_stt(audio)
        route_language = language
        model, initial_prompt, decode_language, _model_name = (
            self._model_for_language(route_language)
        )
        tham_so = dict(
            language=decode_language,
            vad_filter=True,
            vad_parameters=dict(MEETING_VAD_PARAMETERS),
            beam_size=beam_size,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.5,
            compression_ratio_threshold=2.4,
            word_timestamps=True,
            initial_prompt=initial_prompt,
            hotwords=hotwords or None,
        )
        if STT_BATCH_SIZE > 0:
            from faster_whisper import BatchedInferencePipeline

            # condition_on_previous_text không áp dụng ở chế độ batched.
            tham_so.pop("condition_on_previous_text")
            segments, _ = BatchedInferencePipeline(model=model).transcribe(
                stt_audio, batch_size=STT_BATCH_SIZE, **tham_so
            )
        else:
            segments, _ = model.transcribe(stt_audio, **tham_so)
        do_dai = len(audio) / SAMPLE_RATE
        words = []
        rejected_segments = []
        moc = -1
        for s in segments:
            if _segment_is_reliable(s):
                for w in s.words or []:
                    words.append(
                        {
                            "text": w.word.strip(),
                            "start": float(w.start),
                            "end": float(w.end),
                            "language": route_language,
                            "probability": float(w.probability),
                        }
                    )
            else:
                rejected_segments.append(s)
            if do_dai > 0 and on_pt:
                pt = min(99, int(float(s.end) * 100 / do_dai))
                if pt > moc:
                    moc = pt
                    on_pt(pt)
        intervals = _find_recovery_intervals(
            words,
            rejected_segments,
            _speech_windows(stt_audio),
            do_dai,
        )
        recovered = []
        replacement_cores = []
        recovery_debug = []
        for core_start, core_end in intervals:
            slice_start = max(0.0, core_start - RECOVERY_CONTEXT_S)
            slice_end = min(do_dai, core_end + RECOVERY_CONTEXT_S)
            sample_start = int(slice_start * SAMPLE_RATE)
            sample_end = int(slice_end * SAMPLE_RATE)
            retry_segments, _ = model.transcribe(
                stt_audio[sample_start:sample_end],
                language=decode_language,
                vad_filter=False,
                beam_size=max(beam_size, RECOVERY_BEAM_SIZE),
                temperature=0.0,
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
                compression_ratio_threshold=2.8,
                word_timestamps=True,
                initial_prompt=initial_prompt,
                hotwords=hotwords or None,
            )
            interval_recovered = []
            retry_debug = []
            for segment in retry_segments:
                usable = _segment_is_usable_recovery(segment)
                retry_debug.append(
                    {
                        "text": " ".join(
                            word.word.strip()
                            for word in (segment.words or [])
                            if word.word.strip()
                        )[:300],
                        "usable": usable,
                        "avg_logprob": float(
                            getattr(segment, "avg_logprob", 0.0) or 0.0
                        ),
                        "no_speech_prob": float(
                            getattr(segment, "no_speech_prob", 0.0) or 0.0
                        ),
                        "compression_ratio": float(
                            getattr(segment, "compression_ratio", 0.0) or 0.0
                        ),
                    }
                )
                if not usable:
                    continue
                for word in segment.words or []:
                    text = word.word.strip()
                    if not text:
                        continue
                    start = slice_start + float(word.start)
                    end = slice_start + float(word.end)
                    midpoint = (start + end) / 2.0
                    if core_start <= midpoint <= core_end:
                        interval_recovered.append(
                            {
                                "text": text,
                                "start": start,
                                "end": end,
                                "language": route_language,
                                # Từ ở lượt cứu THAY THẾ từ lượt đầu, nên thiếu `probability`
                                # ở đây sẽ mất xác suất của đoạn được cứu. Không phải nguyên
                                # nhân lỗi 28/08 (file thử không kích hoạt lượt cứu), thêm để
                                # nhánh này không tái lặp cùng lỗi.
                                "probability": float(word.probability),
                            }
                        )
            existing = [
                word
                for word in words
                if core_start
                <= (float(word["start"]) + float(word["end"])) / 2.0
                <= core_end
            ]
            if interval_recovered and (
                not existing or len(interval_recovered) > len(existing)
            ):
                recovered.extend(interval_recovered)
                if existing:
                    replacement_cores.append((core_start, core_end))
            recovery_debug.append(
                {
                    "start": round(core_start, 3),
                    "end": round(core_end, 3),
                    "existing": " ".join(word["text"] for word in existing),
                    "accepted": " ".join(
                        word["text"] for word in interval_recovered
                    ),
                    "replaced": bool(
                        interval_recovered
                        and (not existing or len(interval_recovered) > len(existing))
                    ),
                    "retry_segments": retry_debug,
                }
            )
        if replacement_cores:
            words = [
                word
                for word in words
                if not any(
                    core_start
                    <= (float(word["start"]) + float(word["end"])) / 2.0
                    <= core_end
                    for core_start, core_end in replacement_cores
                )
            ]
        words = _merge_word_dicts(words, recovered)
        return (
            words,
            do_dai,
            time.perf_counter() - t0,
            recovery_debug,
            route_language,
            [
                {
                    "start": 0.0,
                    "end": do_dai,
                    "language": route_language,
                    "blocks": [],
                }
            ],
        )

    def _chay_diarize(
        self,
        audio,
        num_speakers: int,
        threshold: float,
        merge_gap_s: float,
        on_pt,
        emb_model: str = "",
        min_on: float = 0.4,
        min_off: float = 0.6,
        diar_threads: int = 0,
    ):
        t0 = time.perf_counter()
        engine = self._engine(
            num_speakers, threshold, emb_model, min_on, min_off, diar_threads
        )
        diar_audio = prepare_audio_for_diarization(audio)

        def _cb(done: int, total: int) -> int:
            if on_pt and total > 0:
                on_pt(min(99, int(done * 100 / total)))
            return 0

        raw = engine.process(diar_audio, callback=_cb).sort_by_start_time()
        segs = [
            {
                "speaker": f"SPEAKER_{int(r.speaker):02d}",
                "start": float(r.start),
                "end": float(r.end),
            }
            for r in raw
            # Lọc theo chính min_on: để cứng 0.4 thì hạ min_on xuống cũng vô nghĩa,
            # vì đoạn ngắn sherpa vừa tách ra sẽ bị cắt bỏ ngay tại đây.
            if float(r.end) - float(r.start) >= min_on
        ]
        segs = _merge_same(segs, merge_gap_s)
        fixed = num_speakers is not None and num_speakers >= 1
        if fixed:
            segs = _renumber(segs)
        else:
            segs = _prune_short(segs, min_sec=8.0, min_ratio=0.04, gap_s=merge_gap_s)
        if on_pt:
            on_pt(100)
        return segs, time.perf_counter() - t0

    def _chay(
        self, audio_bytes: bytes, beam_size: int, hotwords: str, language: str = "vi"
    ):
        from faster_whisper.audio import decode_audio

        lan_dau = self.so_lan_goi == 0
        self.so_lan_goi += 1
        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        t0 = time.perf_counter()
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
        t_decode = time.perf_counter() - t0
        progress = {"value": 0}
        lock = threading.Lock()

        def set_progress(value: int) -> None:
            with lock:
                progress["value"] = int(value)

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                self._chay_stt,
                audio,
                beam_size,
                hotwords,
                set_progress,
                language,
            )
            last_progress = -1
            while not future.done():
                with lock:
                    current = progress["value"]
                if current > last_progress:
                    last_progress = current
                    yield {"loai": "tien_do", "phan_tram": current}
                time.sleep(0.4)
            (
                words,
                do_dai,
                t_gpu,
                recovery_debug,
                resolved_language,
                language_regions,
            ) = future.result()
        model_name = EN_MODEL if resolved_language in {"en", "multi", "mixed"} else VI_MODEL
        yield {
            "loai": "ket_qua",
            "words": words,
            "text": " ".join(w["text"] for w in words),
            "audio_duration_s": do_dai,
            "t_gpu_s": t_gpu,
            "t_decode_s": t_decode,
            "t_nap_model_s": self.t_nap if lan_dau else 0.0,
            "container_lanh": lan_dau,
            "gpu": GPU,
            "beam_size": beam_size,
            "language": resolved_language,
            "model": model_name,
            "language_regions": language_regions,
            "recovery": recovery_debug,
        }

    def _chay_live(
        self,
        audio_bytes: bytes,
        beam_size: int,
        hotwords: str,
        language: str,
        task: str,
        temperature: float,
        condition_on_previous_text: bool,
        no_speech_threshold: float,
        log_prob_threshold: float,
        compression_ratio_threshold: float,
        repetition_penalty: float,
        no_repeat_ngram_size: int,
    ):
        """Decode one worker-segmented utterance without changing batch STT behavior.

        The streaming worker already uses Silero as the authoritative gate. Keeping Modal
        VAD off here preserves thinking pauses and exposes decoder metadata to the quality
        gate instead of silently promoting raw text.
        """
        from faster_whisper.audio import decode_audio

        lan_dau = self.so_lan_goi == 0
        self.so_lan_goi += 1
        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        try:
            t0 = time.perf_counter()
            audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
            t_decode = time.perf_counter() - t0
        finally:
            Path(path).unlink(missing_ok=True)

        model, _batch_prompt, decode_language, model_name = self._model_for_language(
            language
        )
        t0 = time.perf_counter()
        segments, _ = model.transcribe(
            prepare_audio_for_stt(audio),
            language=decode_language,
            task=task,
            vad_filter=False,
            beam_size=beam_size,
            temperature=temperature,
            condition_on_previous_text=condition_on_previous_text,
            no_speech_threshold=no_speech_threshold,
            log_prob_threshold=log_prob_threshold,
            compression_ratio_threshold=compression_ratio_threshold,
            repetition_penalty=repetition_penalty,
            no_repeat_ngram_size=no_repeat_ngram_size,
            word_timestamps=True,
            # Domain vocabulary is a weak lexical hint. The long batch meeting prompt is
            # intentionally excluded from live decode because it can force expected text.
            initial_prompt=None,
            hotwords=hotwords or None,
        )
        words: list[dict] = []
        segment_quality: list[dict] = []
        for segment in segments:
            segment_quality.append(
                {
                    "no_speech_prob": float(segment.no_speech_prob),
                    "avg_logprob": float(segment.avg_logprob),
                    "compression_ratio": float(segment.compression_ratio),
                }
            )
            for word in segment.words or []:
                token = word.word.strip()
                if token:
                    words.append(
                        {
                            "text": token,
                            "start": float(word.start),
                            "end": float(word.end),
                            "language": language,
                            "probability": float(word.probability),
                        }
                    )
        quality = {
            "no_speech_prob": (
                max(item["no_speech_prob"] for item in segment_quality)
                if segment_quality
                else None
            ),
            "avg_logprob": (
                min(item["avg_logprob"] for item in segment_quality)
                if segment_quality
                else None
            ),
            "compression_ratio": (
                max(item["compression_ratio"] for item in segment_quality)
                if segment_quality
                else None
            ),
            "segments": segment_quality,
        }
        yield {
            "loai": "ket_qua",
            "words": words,
            "text": " ".join(word["text"] for word in words),
            "quality": quality,
            "audio_duration_s": len(audio) / SAMPLE_RATE,
            "t_gpu_s": time.perf_counter() - t0,
            "t_decode_s": t_decode,
            "t_nap_model_s": self.t_nap if lan_dau else 0.0,
            "container_lanh": lan_dau,
            "gpu": GPU,
            "beam_size": beam_size,
            "language": language,
            "task": task,
            "model": model_name,
            "decoding": {
                "temperature": temperature,
                "condition_on_previous_text": condition_on_previous_text,
                "no_speech_threshold": no_speech_threshold,
                "log_prob_threshold": log_prob_threshold,
                "compression_ratio_threshold": compression_ratio_threshold,
                "repetition_penalty": repetition_penalty,
                "no_repeat_ngram_size": no_repeat_ngram_size,
                "initial_prompt": None,
                "hotwords": hotwords,
                "vad_filter": False,
            },
        }

    def _pipeline(
        self,
        audio_bytes: bytes,
        beam_size: int,
        num_speakers: int,
        cluster_threshold: float,
        merge_gap_s: float,
        hotwords: str,
        language: str = "vi",
        emb_model: str = "",
        min_on: float = 0.4,
        min_off: float = 0.6,
        diar_threads: int = 0,
    ):
        from faster_whisper.audio import decode_audio

        lan_dau = self.so_lan_goi == 0
        self.so_lan_goi += 1

        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name

        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
        tien_do = {"stt": 0, "diarize": 0}
        khoa = threading.Lock()

        def dat(ten: str):
            def ghi(pt: int) -> None:
                with khoa:
                    tien_do[ten] = int(pt)

            return ghi

        t_wall0 = time.perf_counter()
        stt_emitted = False
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_stt = pool.submit(
                self._chay_stt,
                audio,
                beam_size,
                hotwords,
                dat("stt"),
                language,
            )
            fut_diar = pool.submit(
                self._chay_diarize,
                audio,
                num_speakers,
                cluster_threshold,
                merge_gap_s,
                dat("diarize"),
                emb_model,
                min_on,
                min_off,
                diar_threads,
            )
            # Stream progress while waiting
            while not (fut_stt.done() and fut_diar.done()):
                if fut_stt.done() and not stt_emitted:
                    (
                        early_words,
                        early_audio_dur,
                        early_stt_s,
                        _early_recovery,
                        early_language,
                        _early_regions,
                    ) = fut_stt.result()
                    stt_emitted = True
                    yield {
                        "loai": "stt_ready",
                        "words": early_words,
                        "text": " ".join(w["text"] for w in early_words),
                        "audio_duration_s": early_audio_dur,
                        "stt_s": early_stt_s,
                        "language": early_language,
                    }
                with khoa:
                    yield {
                        "loai": "tien_do",
                        "stt": tien_do["stt"],
                        "diarize": tien_do["diarize"],
                    }
                time.sleep(0.4)
            (
                words,
                audio_dur,
                stt_s,
                recovery_debug,
                resolved_language,
                language_regions,
            ) = fut_stt.result()
            diar, diarize_s = fut_diar.result()
            if not stt_emitted:
                yield {
                    "loai": "stt_ready",
                    "words": words,
                    "text": " ".join(w["text"] for w in words),
                    "audio_duration_s": audio_dur,
                    "stt_s": stt_s,
                    "language": resolved_language,
                }
        wall_s = time.perf_counter() - t_wall0

        with khoa:
            yield {"loai": "tien_do", "stt": 100, "diarize": 100}

        turns = _assign_turns(words, diar, merge_gap_s)
        yield {
            "loai": "ket_qua",
            "turns": turns,
            "diarization": diar,
            "words": words,
            "text": " ".join(w["text"] for w in words),
            "audio_duration_s": audio_dur,
            "stt_s": stt_s,
            "diarize_s": diarize_s,
            "wall_s": wall_s,
            "parallel": True,
            "recovery": recovery_debug,
            "container_lanh": lan_dau,
            "gpu": GPU,
            "t_nap_model_s": self.t_nap if lan_dau else 0.0,
            "language": resolved_language,
            "model": (
                EN_MODEL
                if resolved_language in {"en", "multi", "mixed"}
                else VI_MODEL
            ),
            "language_regions": language_regions,
        }

    @modal.method()
    def probe_do_ngonngu(self, audio_bytes: bytes) -> dict:
        """So chi phí ba cách dò ngôn ngữ — bước này chiếm quá nửa thời gian STT.

        Chỉ để CHẨN ĐOÁN. Đo thật (file 28 phút): dò ~7 phút, transcribe ~5 phút. Nghi
        ngờ chính là `vad_filter=True` bắt Silero quét lại từng cửa sổ, trong khi VAD cả
        file đã tính sẵn ở `_speech_windows`.
        """
        from faster_whisper.audio import decode_audio
        from faster_whisper.vad import VadOptions

        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
        prepared = prepare_audio_for_stt(audio)
        duration = len(prepared) / SAMPLE_RATE

        t0 = time.perf_counter()
        speech = _speech_windows(prepared)
        t_vad = time.perf_counter() - t0

        def _quet(cua_so: float, dung_vad: bool) -> tuple[float, int, list[str]]:
            t = time.perf_counter()
            so_lan = 0
            ket: list[str] = []
            start = 0.0
            while start < duration:
                end = min(duration, start + cua_so)
                co_tieng = any(
                    min(end, se) - max(start, ss) >= 0.3 for ss, se in speech
                )
                if co_tieng:
                    so_lan += 1
                    i0, i1 = int(start * SAMPLE_RATE), int(end * SAMPLE_RATE)
                    try:
                        if dung_vad:
                            d, p, _ = self.model_en.detect_language(
                                prepared[i0:i1],
                                vad_filter=True,
                                vad_parameters=VadOptions(**MEETING_VAD_PARAMETERS),
                                language_detection_threshold=LANGUAGE_ROUTE_THRESHOLD,
                            )
                        else:
                            d, p, _ = self.model_en.detect_language(
                                prepared[i0:i1],
                                language_detection_threshold=LANGUAGE_ROUTE_THRESHOLD,
                            )
                        ket.append(f"{d}:{p:.2f}")
                    except Exception as exc:
                        ket.append(f"ERR:{type(exc).__name__}")
                start = end
            return time.perf_counter() - t, so_lan, ket

        a_s, a_n, a_k = _quet(LANGUAGE_ROUTE_WINDOW_S, True)
        b_s, b_n, b_k = _quet(LANGUAGE_ROUTE_WINDOW_S, False)
        c_s, c_n, c_k = _quet(30.0, True)
        d_s, d_n, d_k = _quet(30.0, False)

        def _tom(ket: list[str]) -> dict:
            dem: dict[str, int] = {}
            for x in ket:
                dem[x.split(":")[0]] = dem.get(x.split(":")[0], 0) + 1
            return dem

        return {
            "thoi_luong_s": round(duration, 1),
            "vad_ca_file_s": round(t_vad, 1),
            "A_15s_vad": {"s": round(a_s, 1), "so_lan": a_n, "ngon_ngu": _tom(a_k)},
            "B_15s_khong_vad": {"s": round(b_s, 1), "so_lan": b_n, "ngon_ngu": _tom(b_k)},
            "C_30s_vad": {"s": round(c_s, 1), "so_lan": c_n, "ngon_ngu": _tom(c_k)},
            "D_30s_khong_vad": {"s": round(d_s, 1), "so_lan": d_n, "ngon_ngu": _tom(d_k)},
        }

    @modal.method()
    def probe_doan_ngan(
        self,
        audio_bytes: bytes,
        cluster_threshold: float = DIAR_CLUSTER_THRESHOLD,
        nguong_ngan_s: float = 1.5,
        nguong_khac_biet: float = 0.5,
    ) -> dict:
        """Đo khoảng cách embedding của từng đoạn ngắn tới mọi cụm.

        Chỉ để CHẨN ĐOÁN, production không gọi: cần biết đoạn ngắn thật sự nằm đâu trong
        không gian embedding trước khi quyết ngưỡng gán lại — chọn ngưỡng mò rồi đo sau
        là cách chắc chắn tự lừa mình.
        """
        import sherpa_onnx
        from faster_whisper.audio import decode_audio

        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
        diar_audio = prepare_audio_for_diarization(audio)

        engine = self._engine(-1, cluster_threshold)
        raw = engine.process(diar_audio).sort_by_start_time()
        segs = [
            {
                "speaker": f"SPEAKER_{int(r.speaker):02d}",
                "start": float(r.start),
                "end": float(r.end),
            }
            for r in raw
            if float(r.end) - float(r.start) >= 0.4
        ]

        extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=EMB_MODEL, num_threads=8
            )
        )
        moi_segs, nhat_ky = _tach_doan_ngan(
            segs, diar_audio, extractor, nguong_ngan_s, nguong_khac_biet
        )
        return {
            "segs_goc": segs,
            "nhat_ky": nhat_ky,
            "so_speaker_goc": len({s["speaker"] for s in segs}),
            "so_speaker_sau": len({s["speaker"] for s in moi_segs}),
        }

    @modal.method()
    def probe_context(self, audio_bytes: bytes, hotwords: str = "") -> dict:
        from faster_whisper.audio import decode_audio

        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
        return self._probe_context(audio, hotwords)

    @modal.method()
    def probe_toc_do(
        self,
        audio_bytes: bytes,
        beam_size: int = 5,
        hotwords: str = "",
        compute_type: str = "",
        speech_pad_ms: int = -1,
        batch_size: int = 0,
        language: str = "vi",
    ) -> dict:
        """CHỈ ĐỂ ĐO — không nằm trên đường production.

        Quét compute_type / beam_size / speech_pad_ms / batch_size mà không phải
        deploy lại mỗi lần. Chạy STT một mình (không kèm diarization) để tách bạch
        biến số. batch_size>0 -> dùng BatchedInferencePipeline.
        """
        from faster_whisper import BatchedInferencePipeline, WhisperModel
        from faster_whisper.audio import decode_audio

        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)

        t_nap = 0.0
        if compute_type and compute_type != "int8_float16":
            t0 = time.perf_counter()
            model = WhisperModel(VI_MODEL, device="cuda", compute_type=compute_type)
            t_nap = time.perf_counter() - t0
        else:
            model = self.model_vi

        vad = dict(MEETING_VAD_PARAMETERS)
        if speech_pad_ms >= 0:
            vad["speech_pad_ms"] = speech_pad_ms

        t0 = time.perf_counter()
        stt_audio = prepare_audio_for_stt(audio)
        chung = dict(
            language="vi",
            vad_filter=True,
            vad_parameters=vad,
            beam_size=beam_size,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.5,
            compression_ratio_threshold=2.4,
            word_timestamps=True,
            initial_prompt=MEETING_INITIAL_PROMPT,
            hotwords=hotwords or None,
        )
        if batch_size > 0:
            # BatchedInferencePipeline gom nhiều cửa sổ VAD decode CÙNG LÚC trên GPU
            # thay vì lần lượt. condition_on_previous_text không áp dụng ở chế độ này.
            chung.pop("condition_on_previous_text")
            segments, _ = BatchedInferencePipeline(model=model).transcribe(
                stt_audio, batch_size=batch_size, **chung
            )
        else:
            segments, _ = model.transcribe(stt_audio, **chung)
        words = []
        for s in segments:
            if _segment_is_reliable(s):
                for w in s.words or []:
                    words.append(w.word.strip())
        t_stt = time.perf_counter() - t0
        return {
            "text": " ".join(words),
            "so_tu": len(words),
            "t_stt_s": t_stt,
            "t_nap_s": t_nap,
            "audio_duration_s": len(audio) / SAMPLE_RATE,
            "compute_type": compute_type or "int8_float16",
            "beam_size": beam_size,
            "speech_pad_ms": vad["speech_pad_ms"],
            "batch_size": batch_size,
        }

    @modal.method()
    def warm(self) -> dict:
        """Confirm @modal.enter model loading without decoding fake/silent audio."""
        return {
            "ready": True,
            "model": VI_MODEL,
            "gpu": GPU,
            "model_load_s": self.t_nap,
        }

    @modal.method()
    def transcribe(
        self,
        audio_bytes: bytes,
        beam_size: int = 5,
        hotwords: str = "",
        language: str = "vi",
    ) -> dict:
        for buoc in self._chay(audio_bytes, beam_size, hotwords, language):
            if buoc["loai"] == "ket_qua":
                return buoc
        raise RuntimeError("không nhận được kết quả")

    @modal.method()
    def transcribe_stream(
        self,
        audio_bytes: bytes,
        beam_size: int = 5,
        hotwords: str = "",
        language: str = "vi",
        streaming_profile: bool = False,
        task: str = "transcribe",
        temperature: float = 0.0,
        condition_on_previous_text: bool = False,
        no_speech_threshold: float = 0.6,
        log_prob_threshold: float = -1.0,
        compression_ratio_threshold: float = 2.4,
        repetition_penalty: float = 1.05,
        no_repeat_ngram_size: int = 0,
    ):
        if streaming_profile:
            yield from self._chay_live(
                audio_bytes,
                beam_size,
                hotwords,
                language,
                task,
                temperature,
                condition_on_previous_text,
                no_speech_threshold,
                log_prob_threshold,
                compression_ratio_threshold,
                repetition_penalty,
                no_repeat_ngram_size,
            )
        else:
            # STT-only batch/canonical callers keep the production recovery, prompt,
            # language routing, and preprocessing path unchanged.
            yield from self._chay(audio_bytes, beam_size, hotwords, language)

    @modal.method()
    def pipeline_stream(
        self,
        audio_bytes: bytes,
        beam_size: int = 5,
        num_speakers: int = -1,
        cluster_threshold: float = DIAR_CLUSTER_THRESHOLD,
        merge_gap_s: float = 0.8,
        hotwords: str = "",
        language: str = "vi",
        emb_model: str = "",
        min_on: float = 0.4,
        min_off: float = 0.6,
        diar_threads: int = 0,
    ):
        yield from self._pipeline(
            audio_bytes,
            beam_size,
            num_speakers,
            cluster_threshold,
            merge_gap_s,
            hotwords,
            language,
            emb_model,
            min_on,
            min_off,
            diar_threads,
        )

    @modal.method()
    def pipeline(
        self,
        audio_bytes: bytes,
        beam_size: int = 5,
        num_speakers: int = -1,
        cluster_threshold: float = DIAR_CLUSTER_THRESHOLD,
        merge_gap_s: float = 0.8,
        hotwords: str = "",
        language: str = "vi",
        emb_model: str = "",
        min_on: float = 0.4,
        min_off: float = 0.6,
        diar_threads: int = 0,
    ) -> dict:
        """Cancellable non-generator handle over the unchanged canonical pipeline."""
        for event in self._pipeline(
            audio_bytes,
            beam_size,
            num_speakers,
            cluster_threshold,
            merge_gap_s,
            hotwords,
            language,
            emb_model,
            min_on,
            min_off,
            diar_threads,
        ):
            if event.get("loai") == "ket_qua":
                return event
        raise RuntimeError("Modal pipeline không trả về kết quả cuối")


# ĐO PHƯƠNG ÁN TÁCH TIẾN TRÌNH (doc 19 §7).
#
# Diarization chạy sherpa-onnx ONNX Runtime trên CPU — KHÔNG dùng GPU chút nào
# (không có provider CUDA, xem _engine). Nên tách nó sang container CPU-only:
#   - xoá tranh chấp GIL với faster-whisper (doc 13 §5b: STT nhanh hơn 1,5x khi
#     diarization đã xong)
#   - KHÔNG trả tiền GPU cho việc không dùng GPU
@app.cls(cpu=16.0, image=image, scaledown_window=300, timeout=7200)
class DiarizeCPU:
    # Mượn _engine của PhoWhisperGPU: nó chỉ đọc self._diar_base và
    # self._emb_cache (tạo lazy), DiarizeCPU dựng đủ cả hai trong nap().
    _engine = PhoWhisperGPU._engine

    @modal.enter()
    def nap(self) -> None:
        import sherpa_onnx

        # Dựng _diar_base giống PhoWhisperGPU.nap để _engine() dùng lại được.
        self._diar_base = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=SEG_MODEL
                ),
                num_threads=DIAR_NUM_THREADS,
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=EMB_MODEL,
                num_threads=DIAR_NUM_THREADS,
            ),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=-1, threshold=DIAR_CLUSTER_THRESHOLD
            ),
        )
        self.so_lan_goi = 0

    @modal.method()
    def chay(
        self,
        audio_bytes: bytes,
        num_speakers: int = -1,
        cluster_threshold: float = DIAR_CLUSTER_THRESHOLD,
        merge_gap_s: float = 0.8,
        progress_key: str = "",
    ) -> dict:
        from faster_whisper.audio import decode_audio

        self.so_lan_goi += 1
        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        t_decode0 = time.perf_counter()
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
        t_decode = time.perf_counter() - t_decode0

        # Bơm tiến độ ra Dict cho client đọc. Có TIẾT LƯU: sherpa gọi callback rất dày, mà
        # mỗi lần ghi Dict là một vòng mạng — ghi hết sẽ tốn nhiều thời gian hơn cả phần
        # tính toán. Chỉ ghi khi số phần trăm thật sự đổi VÀ cách lần ghi trước >= 0.5s.
        moc = {"pct": -1, "t": 0.0, "so_lan": 0, "so_ghi": 0, "loi": ""}

        def _bao(pct: int) -> None:
            moc["so_lan"] += 1
            if not progress_key:
                return
            gio = time.perf_counter()
            if pct == moc["pct"] or gio - moc["t"] < 0.5:
                return
            moc.update(pct=pct, t=gio)
            try:
                diar_progress[progress_key] = pct
                moc["so_ghi"] += 1
            except Exception as exc:
                # Kênh tiến độ hỏng KHÔNG được làm hỏng diarization — thanh đứng im còn
                # hơn mất kết quả đã tính. Nhưng phải GIỮ LẠI lỗi: nuốt im lặng thì lần
                # sau lại phải deploy mù để đoán xem hỏng ở đâu.
                if not moc["loi"]:
                    moc["loi"] = f"{type(exc).__name__}: {exc}"[:200]

        t0 = time.perf_counter()
        try:
            segs, t_diar = PhoWhisperGPU._chay_diarize(
                self, audio, num_speakers, cluster_threshold, merge_gap_s, _bao, "", 0.4, 0.6, 0
            )
        finally:
            # Dọn khoá, nếu không Dict sẽ phình theo từng lượt chạy.
            if progress_key:
                try:
                    del diar_progress[progress_key]
                except Exception:
                    pass
        return {
            "segments": segs,
            # Chẩn đoán kênh tiến độ — rẻ, và là thứ duy nhất phân biệt được "sherpa không
            # gọi callback" với "gọi rồi nhưng ghi Dict hỏng".
            "tien_do_so_lan_callback": moc["so_lan"],
            "tien_do_so_lan_ghi": moc["so_ghi"],
            "tien_do_loi": moc["loi"],
            "t_diar_s": t_diar,
            "t_decode_s": t_decode,
            "t_tong_s": time.perf_counter() - t0,
            "audio_duration_s": len(audio) / SAMPLE_RATE,
        }


@app.local_entrypoint()
def main(audio: str, beam_size: int = 5, lan: int = 1, hotwords: str = "") -> None:
    du_lieu = Path(audio).read_bytes()
    print(f"file: {audio} · {len(du_lieu) / 1024 / 1024:.1f} MB · beam={beam_size}\n")
    may = PhoWhisperGPU()
    for i in range(1, lan + 1):
        t0 = time.perf_counter()
        kq = None
        for buoc in may.pipeline_stream.remote_gen(
            du_lieu,
            beam_size=beam_size,
            hotwords=hotwords,
        ):
            if buoc.get("loai") == "tien_do":
                print(f"  tiến độ stt={buoc.get('stt')}% diarize={buoc.get('diarize')}%")
            else:
                kq = buoc
        assert kq is not None
        print(f"--- lần {i} --- wall={time.perf_counter() - t0:.1f}s turns={len(kq['turns'])}")
        from jiwer import Compose, RemoveMultipleSpaces, RemovePunctuation, Strip, ToLowerCase

        from src.services.transcript_postprocess import clean_transcript_text

        raw_text = kq["text"]
        clean_text = clean_transcript_text(raw_text)
        reference_path = Path(audio).with_suffix(".md")
        if reference_path.is_file():
            import jiwer

            normalize = Compose(
                [ToLowerCase(), RemovePunctuation(), RemoveMultipleSpaces(), Strip()]
            )
            reference = normalize(reference_path.read_text(encoding="utf-8"))
            raw = normalize(raw_text)
            clean = normalize(clean_text)
            print(
                f"WER raw={jiwer.wer(reference, raw):.2%} "
                f"clean={jiwer.wer(reference, clean):.2%} "
                f"CER clean={jiwer.cer(reference, clean):.2%}"
            )
