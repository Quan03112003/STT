"""Speaker diarization bằng sherpa-onnx (ONNX, nhẹ hơn pyannote.audio đầy đủ).

Pipeline: audio 16k mono → segmentation ONNX + embedding → clustering
→ [{speaker, start, end}].

ƯỚC LƯỢNG SỐ NGƯỜI (không cần nhập tay):
  `num_clusters=-1` + `threshold` (FastClustering). threshold LỚN → ÍT speaker hơn.
  Sau đó `prune_spurious_speakers` gộp các nhãn nói quá ít (role ảo do kênh/ồn/prosody).
"""

from __future__ import annotations

from collections import defaultdict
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
    num_speakers: int,
    cluster_threshold: float,
    num_threads: int,
    min_duration_on: float,
    min_duration_off: float,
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
        min_duration_on=min_duration_on,
        min_duration_off=min_duration_off,
    )
    if not config.validate():
        raise RuntimeError("Cấu hình diarization không hợp lệ — kiểm tra file model.")
    return sherpa_onnx.OfflineSpeakerDiarization(config)


def prune_spurious_speakers(
    segments: list[DiarizationSegment],
    *,
    min_sec: float,
    min_ratio: float,
    merge_gap_s: float,
) -> list[DiarizationSegment]:
    """Gộp speaker nói quá ít vào nhãn lân cận — chữa over-split khi auto-cluster.

    Không cần biết trước số người: chỉ giữ những giọng có đủ thời lượng nói thật.
    """
    if not segments or (min_sec <= 0 and min_ratio <= 0):
        return segments

    dur: dict[str, float] = defaultdict(float)
    for s in segments:
        dur[s.speaker] += s.duration
    total = sum(dur.values()) or 1.0
    floor = max(min_sec, total * min_ratio)
    keep = {sp for sp, d in dur.items() if d >= floor}
    if not keep:
        # File rất ngắn: giữ speaker nói nhiều nhất
        keep = {max(dur, key=dur.get)}
    if len(keep) == len(dur):
        return _renumber_speakers(segments)

    remapped: list[DiarizationSegment] = []
    for i, s in enumerate(segments):
        if s.speaker in keep:
            remapped.append(
                DiarizationSegment(speaker=s.speaker, start=s.start, end=s.end)
            )
            continue
        prev = next((x for x in reversed(remapped) if x.speaker in keep), None)
        nxt = next((x for x in segments[i + 1 :] if x.speaker in keep), None)
        if prev and nxt:
            target = (
                prev.speaker
                if (s.start - prev.end) <= (nxt.start - s.end)
                else nxt.speaker
            )
        elif prev:
            target = prev.speaker
        elif nxt:
            target = nxt.speaker
        else:
            target = next(iter(keep))
        remapped.append(DiarizationSegment(speaker=target, start=s.start, end=s.end))

    merged = merge_speaker_segments(remapped, gap_s=merge_gap_s)
    return _renumber_speakers(merged)


def _renumber_speakers(segments: list[DiarizationSegment]) -> list[DiarizationSegment]:
    """SPEAKER_00..N theo thứ tự xuất hiện — UI/đếm role ổn định."""
    order: dict[str, str] = {}
    out: list[DiarizationSegment] = []
    for s in segments:
        if s.speaker not in order:
            order[s.speaker] = f"SPEAKER_{len(order):02d}"
        out.append(DiarizationSegment(speaker=order[s.speaker], start=s.start, end=s.end))
    return out


def diarize_audio(
    audio: np.ndarray,
    sample_rate: int = 16000,
    *,
    num_speakers: int | None = None,
    cluster_threshold: float | None = None,
    merge_gap_s: float | None = None,
    prune_speakers: bool = True,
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

    # User chọn N (≥1) → ép đúng N cluster, không prune.
    # None / không hợp lệ → dùng cấu hình (thường -1 = auto + prune speaker ảo).
    fixed = num_speakers is not None and num_speakers >= 1
    n = num_speakers if fixed else settings.diarization_num_speakers
    thr = (
        settings.diarization_cluster_threshold
        if cluster_threshold is None
        else cluster_threshold
    )
    engine = get_diarization_engine(
        n,
        thr,
        settings.diarization_num_threads,
        settings.diarization_min_duration_on,
        settings.diarization_min_duration_off,
    )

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
        if float(r.end) - float(r.start) >= settings.diarization_min_duration_on
    ]

    gap = settings.diarization_merge_gap_s if merge_gap_s is None else merge_gap_s
    segments = merge_speaker_segments(segments, gap_s=gap)
    if fixed or not prune_speakers:
        return _renumber_speakers(segments)
    return prune_spurious_speakers(
        segments,
        min_sec=settings.diarization_min_speaker_sec,
        min_ratio=settings.diarization_min_speaker_ratio,
        merge_gap_s=gap,
    )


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
