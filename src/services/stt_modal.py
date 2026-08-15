"""Client gọi PhoWhisper + diarization trên Modal.

    modal deploy modal_app.py

Khi `STT_BACKEND=modal`, cả STT lẫn tách người nói chạy trên cloud (`pipeline_stream`).
Máy local chỉ gửi file và nhận turns — không nạp PhoWhisper/sherpa.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from src.config import get_settings
from src.services.transcript_postprocess import clean_transcript_text
from src.services.transcription import TimedWord

logger = logging.getLogger(__name__)


class ModalSTTError(RuntimeError):
    """Không gọi được STT/pipeline trên Modal."""


def _lay_lop_gpu():
    import modal

    settings = get_settings()
    try:
        return modal.Cls.from_name(
            settings.modal_app_name,
            settings.modal_class_name,
            environment_name=settings.modal_environment,
        )
    except Exception as exc:
        raise ModalSTTError(
            f"Không tìm thấy app '{settings.modal_app_name}' trên Modal. "
            "Deploy trước bằng: modal deploy modal_app.py"
        ) from exc


def transcribe_file_modal(
    audio_path: str | Path,
    on_progress: Callable[[int], None] | None = None,
) -> tuple[list[TimedWord], str, float, dict]:
    """STT thuần trên Modal (không diarize)."""
    settings = get_settings()
    du_lieu = Path(audio_path).read_bytes()
    lop_gpu = _lay_lop_gpu()

    t0 = time.perf_counter()
    kq = None
    try:
        for buoc in lop_gpu().transcribe_stream.remote_gen(
            du_lieu, beam_size=settings.whisper_beam_size
        ):
            if buoc.get("loai") == "tien_do":
                if on_progress:
                    on_progress(int(buoc["phan_tram"]))
            else:
                kq = buoc
    except Exception as exc:
        raise ModalSTTError(f"Gọi Modal thất bại: {exc}") from exc
    t_mang = time.perf_counter() - t0

    if kq is None:
        raise ModalSTTError("Modal không trả về kết quả cuối")

    words = [
        TimedWord(text=w["text"], start=float(w["start"]), end=float(w["end"]))
        for w in kq["words"]
    ]
    so_do = {
        "t_gpu_s": kq["t_gpu_s"],
        "t_decode_s": kq["t_decode_s"],
        "t_nap_model_s": kq["t_nap_model_s"],
        "container_lanh": kq["container_lanh"],
        "gpu": kq["gpu"],
        "t_tong_client_s": t_mang,
        "t_mang_va_cho_s": t_mang
        - kq["t_gpu_s"]
        - kq["t_decode_s"]
        - kq["t_nap_model_s"],
    }
    logger.info(
        "Modal STT: gpu=%.1fs mạng+chờ=%.1fs lạnh=%s",
        so_do["t_gpu_s"],
        so_do["t_mang_va_cho_s"],
        so_do["container_lanh"],
    )
    text = clean_transcript_text(" ".join(word.text for word in words))
    return words, text, float(kq["audio_duration_s"]), so_do


def diarize_and_transcribe_modal(
    audio_path: str | Path,
    *,
    num_speakers: int | None = None,
    cluster_threshold: float | None = None,
    on_progress: Callable[[dict[str, int]], None] | None = None,
):
    """STT + diarization đầy đủ trên Modal."""
    from src.services.diarization import DiarizationSegment
    from src.services.diarize_stt import DiarizeSTTResult, SpeakerTurn

    settings = get_settings()
    du_lieu = Path(audio_path).read_bytes()
    lop_gpu = _lay_lop_gpu()

    # None / không hợp lệ → -1 (auto trên Modal)
    n_spk = (
        int(num_speakers)
        if num_speakers is not None and num_speakers >= 1
        else -1
    )
    thr = (
        float(cluster_threshold)
        if cluster_threshold is not None
        else settings.diarization_cluster_threshold
    )

    t0 = time.perf_counter()
    kq = None
    try:
        for buoc in lop_gpu().pipeline_stream.remote_gen(
            du_lieu,
            beam_size=settings.whisper_beam_size,
            num_speakers=n_spk,
            cluster_threshold=thr,
            merge_gap_s=settings.diarization_merge_gap_s,
        ):
            if buoc.get("loai") == "tien_do":
                if on_progress:
                    on_progress(
                        {
                            "stt": int(buoc.get("stt", 0)),
                            "diarize": int(buoc.get("diarize", 0)),
                        }
                    )
            else:
                kq = buoc
    except Exception as exc:
        raise ModalSTTError(f"Gọi Modal pipeline thất bại: {exc}") from exc

    if kq is None:
        raise ModalSTTError("Modal pipeline không trả về kết quả cuối")

    if on_progress:
        on_progress({"stt": 100, "diarize": 100})

    turns = []
    for raw_turn in kq.get("turns", []):
        text = clean_transcript_text(raw_turn["text"])
        if text:
            turns.append(
                SpeakerTurn(
                    speaker=raw_turn["speaker"],
                    text=text,
                    start=float(raw_turn["start"]),
                    duration=float(raw_turn["duration"]),
                )
            )
    diar = [
        DiarizationSegment(
            speaker=s["speaker"],
            start=float(s["start"]),
            end=float(s["end"]),
        )
        for s in kq.get("diarization", [])
    ]

    wall_client = time.perf_counter() - t0
    logger.info(
        "Modal pipeline: stt=%.1fs diarize=%.1fs wall_modal=%.1fs client=%.1fs lạnh=%s turns=%d",
        kq.get("stt_s", 0),
        kq.get("diarize_s", 0),
        kq.get("wall_s", 0),
        wall_client,
        kq.get("container_lanh"),
        len(turns),
    )

    return DiarizeSTTResult(
        turns=turns,
        diarization=diar,
        audio_duration_s=float(kq["audio_duration_s"]),
        diarize_s=float(kq.get("diarize_s", 0)),
        stt_s=float(kq.get("stt_s", 0)),
        wall_s=float(kq.get("wall_s", wall_client)),
        mode="align",
        parallel=bool(kq.get("parallel", True)),
    )
