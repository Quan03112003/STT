"""Xuất clip demo ngắn theo từng SPEAKER để thư ký nghe và gán nhãn."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from src.services.diarization import DiarizationSegment
from src.services.transcription import SAMPLE_RATE


@dataclass
class EnrollClip:
    speaker: str
    path: Path
    start: float
    duration: float
    rms: float

    def to_dict(self) -> dict:
        return {
            "speaker": self.speaker,
            "path": str(self.path),
            "start": round(self.start, 3),
            "duration": round(self.duration, 3),
            "rms": round(self.rms, 5),
        }


def _rms(pcm: np.ndarray) -> float:
    if pcm.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(pcm.astype(np.float64))) + 1e-12))


def _pick_best_segments(
    segs: list[DiarizationSegment],
    audio: np.ndarray,
    *,
    min_s: float,
    max_s: float,
    per_speaker: int,
) -> list[DiarizationSegment]:
    """Chọn đoạn tốt nhất / speaker: ưu tiên dài trong [min_s, max_s], RMS cao."""
    by_sp: dict[str, list[DiarizationSegment]] = {}
    for s in segs:
        by_sp.setdefault(s.speaker, []).append(s)

    picked: list[DiarizationSegment] = []
    for _sp, items in sorted(by_sp.items()):
        scored: list[tuple[float, DiarizationSegment, float]] = []
        for seg in items:
            # cắt/cắt ngắn về cửa sổ enroll
            dur = seg.duration
            if dur < min_s * 0.5:
                continue
            start = seg.start
            end = seg.end
            if dur > max_s:
                # lấy giữa đoạn (thường rõ giọng hơn đầu/cuối)
                mid = (start + end) / 2
                start = max(seg.start, mid - max_s / 2)
                end = min(seg.end, start + max_s)
                start = max(seg.start, end - max_s)
            i0 = int(start * SAMPLE_RATE)
            i1 = int(end * SAMPLE_RATE)
            chunk = audio[i0:i1]
            r = _rms(chunk)
            # điểm: độ dài hữu ích + năng lượng
            use_dur = end - start
            score = use_dur * 0.5 + r * 10.0
            scored.append(
                (
                    score,
                    DiarizationSegment(speaker=seg.speaker, start=start, end=end),
                    r,
                )
            )
        scored.sort(key=lambda x: x[0], reverse=True)
        for item in scored[:per_speaker]:
            picked.append(item[1])
    return picked


def export_enroll_clips(
    audio: np.ndarray,
    diar_segs: list[DiarizationSegment],
    out_dir: str | Path,
    *,
    sample_rate: int = SAMPLE_RATE,
    min_s: float = 3.0,
    max_s: float = 8.0,
    per_speaker: int = 1,
) -> list[EnrollClip]:
    """
    Ghi WAV mono 16-bit PCM vào out_dir/SPEAKER_xx.wav (hoặc _2 nếu nhiều clip).
    """
    if sample_rate != SAMPLE_RATE:
        # audio đầu vào pipeline luôn 16k; giữ đơn giản
        pass

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    picks = _pick_best_segments(
        diar_segs, audio, min_s=min_s, max_s=max_s, per_speaker=per_speaker
    )

    # đếm theo speaker để đặt tên file
    counts: dict[str, int] = {}
    clips: list[EnrollClip] = []
    for seg in picks:
        n = counts.get(seg.speaker, 0) + 1
        counts[seg.speaker] = n
        fname = f"{seg.speaker}.wav" if n == 1 else f"{seg.speaker}_{n}.wav"
        path = out / fname
        i0 = int(seg.start * SAMPLE_RATE)
        i1 = int(seg.end * SAMPLE_RATE)
        chunk = np.asarray(audio[i0:i1], dtype=np.float32)
        if chunk.size < int(0.3 * SAMPLE_RATE):
            continue
        sf.write(str(path), chunk, SAMPLE_RATE, subtype="PCM_16")
        clips.append(
            EnrollClip(
                speaker=seg.speaker,
                path=path,
                start=seg.start,
                duration=seg.duration,
                rms=_rms(chunk),
            )
        )
    return clips
