"""Speaker diarization bằng sherpa-onnx (ONNX, nhẹ hơn pyannote.audio đầy đủ).

Pipeline: audio 16k mono → segmentation ONNX + embedding → clustering
→ [{speaker, start, end}].
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from src.config import get_settings


@dataclass
class DiarizationSegment:
    speaker: str  # SPEAKER_00, SPEAKER_01, ...
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def to_dict(self) -> dict:
        return {
            "speaker": self.speaker,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": round(self.duration, 3),
        }


def models_ready() -> bool:
    settings = get_settings()
    return (
        Path(settings.diarization_segmentation_model).is_file()
        and Path(settings.diarization_embedding_model).is_file()
    )


@lru_cache
def get_diarization_engine(
    num_speakers: int, cluster_threshold: float, num_threads: int
):
    """Load sherpa-onnx OfflineSpeakerDiarization (CPU ONNX)."""
    import sherpa_onnx

    settings = get_settings()
    seg = Path(settings.diarization_segmentation_model)
    emb = Path(settings.diarization_embedding_model)
    if not seg.is_file() or not emb.is_file():
        raise FileNotFoundError(
            "Thiếu model diarization. Chạy:\n"
            "  powershell -ExecutionPolicy Bypass -File scripts/download_diarization_models.ps1\n"
            f"  cần: {seg}\n  cần: {emb}"
        )

    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(seg)
            ),
            num_threads=num_threads,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(emb),
            num_threads=num_threads,
        ),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=num_speakers,
            threshold=cluster_threshold,
        ),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        raise RuntimeError("Cấu hình diarization không hợp lệ — kiểm tra file model.")
    return sherpa_onnx.OfflineSpeakerDiarization(config)


def diarize_audio(
    audio: np.ndarray,
    sample_rate: int = 16000,
    *,
    num_speakers: int | None = None,
    cluster_threshold: float | None = None,
    merge_gap_s: float | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> list[DiarizationSegment]:
    """Chạy diarization trên buffer float32 mono.

    `on_progress(phan_tram)` — báo tiến độ 0-100. sherpa gọi callback này TRONG luồng đang
    chạy `process()`, nên hàm truyền vào tuyệt đối không được đụng SQLAlchemy Session
    (Session không thread-safe). Chỉ ghi vào biến/dict rồi để luồng khác đẩy xuống DB.
    """
    settings = get_settings()
    pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
    if pcm.size == 0:
        return []

    n = settings.diarization_num_speakers if num_speakers is None else num_speakers
    thr = (
        settings.diarization_cluster_threshold
        if cluster_threshold is None
        else cluster_threshold
    )
    engine = get_diarization_engine(n, thr, settings.diarization_num_threads)

    if sample_rate != engine.sample_rate:
        from scipy import signal

        pcm = signal.resample_poly(pcm, engine.sample_rate, sample_rate).astype(
            np.float32
        )

    # sherpa nhận callback (đã_xử_lý, tổng) -> int; trả 0 để tiếp tục chạy.
    # Bọc try/except vì lỗi ném ra từ callback sẽ băng qua ranh giới C++/pybind11 —
    # một lỗi vặt khi báo tiến độ không được phép làm hỏng cả job.
    def _bao(da_xong: int, tong: int) -> int:
        if on_progress and tong > 0:
            try:
                on_progress(min(100, int(da_xong * 100 / tong)))
            except Exception:
                pass
        return 0

    raw = engine.process(pcm, callback=_bao if on_progress else None).sort_by_start_time()
    segments = [
        DiarizationSegment(
            speaker=f"SPEAKER_{int(r.speaker):02d}",
            start=float(r.start),
            end=float(r.end),
        )
        for r in raw
        if float(r.end) - float(r.start) >= 0.3
    ]

    gap = settings.diarization_merge_gap_s if merge_gap_s is None else merge_gap_s
    return merge_speaker_segments(segments, gap_s=gap)


def merge_speaker_segments(
    segments: list[DiarizationSegment],
    gap_s: float = 0.8,
) -> list[DiarizationSegment]:
    """Gộp đoạn liền kề cùng speaker để giảm số lần gọi Whisper."""
    if not segments:
        return []
    ordered = sorted(segments, key=lambda s: (s.start, s.end))
    out = [
        DiarizationSegment(
            speaker=ordered[0].speaker, start=ordered[0].start, end=ordered[0].end
        )
    ]
    for seg in ordered[1:]:
        last = out[-1]
        if seg.speaker == last.speaker and seg.start - last.end <= gap_s:
            last.end = max(last.end, seg.end)
        else:
            out.append(
                DiarizationSegment(speaker=seg.speaker, start=seg.start, end=seg.end)
            )
    return out
