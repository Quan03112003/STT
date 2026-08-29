"""Pipeline: MP3 → STT cả file (GPU) + diarize (CPU) → gán speaker theo timestamp.

Align + parallel: chữ ≈ STT thuần, wall ≈ max(diarize, stt). Không LLM.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from faster_whisper.audio import decode_audio

from src.config import get_settings
from src.services.diarization import DiarizationSegment, diarize_audio, models_ready
from src.services.transcript_postprocess import clean_transcript_text
from src.services.transcription import (
    SAMPLE_RATE,
    TimedWord,
    get_whisper_model,
    transcribe_pcm_words,
)


@dataclass
class SpeakerTurn:
    speaker: str
    text: str
    start: float
    duration: float
    # Nhỏ nhất trong các `TimedWord.confidence` đã gộp vào turn này — "mắt xích yếu nhất",
    # đúng tinh thần HITL #1: 1 từ/số nghe nhầm giữa 1 câu trôi chảy là chỗ nguy hiểm nhất
    # (xem `confidence_scorer.py`). None nếu không có từ nào có confidence (fallback segment).
    confidence: float | None = None
    # Từng từ đã gộp vào turn này, kèm xác suất — để tô đỏ ĐÚNG chữ nghe sai thay vì cả
    # đoạn (đoạn trung bình 87 từ). None với nhánh fallback không có xác suất từ.
    words: list[dict] | None = None

    def to_dict(self) -> dict:
        return {
            "speaker": self.speaker,
            "text": self.text,
            "start": round(self.start, 3),
            "duration": round(self.duration, 3),
            "confidence": self.confidence,
        }


@dataclass
class DiarizeSTTResult:
    turns: list[SpeakerTurn] = field(default_factory=list)
    diarization: list[DiarizationSegment] = field(default_factory=list)
    audio_duration_s: float = 0.0
    diarize_s: float = 0.0
    stt_s: float = 0.0
    wall_s: float = 0.0
    mode: str = "align"
    parallel: bool = False

    def to_json(self) -> list[dict]:
        return [t.to_dict() for t in self.turns]

    @property
    def total_s(self) -> float:
        if self.wall_s > 0:
            return self.wall_s
        return self.diarize_s + self.stt_s


def _clean_stt_text(text: str) -> str:
    return clean_transcript_text(text)


def _speaker_at(t: float, diar_segs: list[DiarizationSegment]) -> str | None:
    for seg in diar_segs:
        if seg.start <= t < seg.end:
            return seg.speaker
    return None


def _nearest_speaker(t: float, diar_segs: list[DiarizationSegment]) -> str:
    if not diar_segs:
        return "SPEAKER_00"
    best = diar_segs[0]
    best_d = abs(t - (best.start + best.end) / 2)
    for seg in diar_segs:
        if t < seg.start:
            d = seg.start - t
        elif t >= seg.end:
            d = t - seg.end
        else:
            return seg.speaker
        if d < best_d:
            best_d = d
            best = seg
    return best.speaker


def _tu_trong_turn(words: list[TimedWord]) -> list[dict] | None:
    """Danh sách từ kèm mốc + xác suất, đúng hình dạng `transcript_segments.words`.

    VÌ SAO PHẢI GIỮ LẠI: `_do_tin_cay_toi_thieu` bên dưới đã duyệt qua đúng các từ này để
    lấy `min(confidence)` rồi VỨT danh sách đi — turn giữ được con số 0.27 nhưng mất sạch
    thông tin từ nào tạo ra con số đó. Hệ quả đo được trên màn duyệt: đoạn hiện badge "27%"
    và viền đỏ (đọc từ `confidence`) nhưng KHÔNG tô đỏ được chữ nào (đọc từ `words`), nên
    người duyệt vẫn phải dò cả đoạn bằng mắt — đúng thứ tính năng tô-đỏ-từng-chữ sinh ra
    để bỏ đi.

    Mốc thời gian đổi sang ms tuyệt đối theo file gốc, khớp `TuTrongDoan` mà FE dùng để tua
    audio. `p=None` giữ nguyên, KHÔNG suy thành 0.0: không đo được khác với "chắc chắn sai".
    """
    if not words:
        return None
    return [
        {
            "text": w.text,
            "start_ms": max(0, round(w.start * 1000)),
            "end_ms": max(0, round(w.end * 1000)),
            "p": w.confidence,
        }
        for w in words
    ]


def _do_tin_cay_toi_thieu(words: list[TimedWord]) -> float | None:
    """Nhỏ nhất trong các `word.confidence` đã gộp vào 1 turn — None nếu không từ nào có."""
    xac_suat = [w.confidence for w in words if w.confidence is not None]
    if not xac_suat:
        return None
    return min(xac_suat)


def _assign_words_to_turns(
    words: list[TimedWord],
    diar_segs: list[DiarizationSegment],
    *,
    merge_gap_s: float,
) -> list[SpeakerTurn]:
    if not words:
        return []

    labeled: list[tuple[str, TimedWord]] = []
    for w in words:
        sp = _speaker_at(w.mid, diar_segs)
        if sp is None:
            sp = _nearest_speaker(w.mid, diar_segs)
        labeled.append((sp, w))

    turns: list[SpeakerTurn] = []
    cur_sp = labeled[0][0]
    buf = [labeled[0][1]]
    t0 = labeled[0][1].start
    t1 = labeled[0][1].end

    for sp, w in labeled[1:]:
        gap = w.start - t1
        same = sp == cur_sp and gap <= merge_gap_s
        if same:
            buf.append(w)
            t1 = max(t1, w.end)
            continue
        text = _clean_stt_text(" ".join(x.text for x in buf))
        if text:
            turns.append(
                SpeakerTurn(
                    speaker=cur_sp,
                    text=text,
                    start=t0,
                    duration=max(0.0, t1 - t0),
                    confidence=_do_tin_cay_toi_thieu(buf),
                    words=_tu_trong_turn(buf),
                )
            )
        cur_sp = sp
        buf = [w]
        t0, t1 = w.start, w.end

    text = _clean_stt_text(" ".join(x.text for x in buf))
    if text:
        turns.append(
            SpeakerTurn(
                speaker=cur_sp,
                text=text,
                start=t0,
                duration=max(0.0, t1 - t0),
                confidence=_do_tin_cay_toi_thieu(buf),
                words=_tu_trong_turn(buf),
            )
        )
    return turns


def _stt_words(
    audio: np.ndarray,
    audio_path: str | None = None,
    on_progress: Callable[[int], None] | None = None,
    hotwords: str | None = None,
) -> tuple[list[TimedWord], float]:
    """STT ra danh sách từ kèm mốc thời gian. Chạy tại máy hay trên Modal tuỳ `stt_backend`.

    `audio_path` chỉ dùng cho backend `modal`: gửi file gốc đã nén (vài MB) thay vì mảng PCM
    đã giải mã (hàng trăm MB). Modal decode lại từ cùng file nên mốc thời gian vẫn nằm trên
    cùng trục với bản diarize ở máy local — điều kiện bắt buộc để `_assign_words_to_turns`
    ghép đúng.
    """
    settings = get_settings()
    t1 = time.perf_counter()

    if settings.stt_backend == "modal":
        if not audio_path:
            raise ValueError("backend 'modal' cần audio_path để gửi file gốc")
        from src.services.stt_modal import transcribe_file_modal

        words, _full, _dur, _so_do = transcribe_file_modal(
            audio_path,
            on_progress=on_progress,
            hotwords=hotwords,
        )
        # `modal_app.py` cố ý chặn trần 99% trong lúc GPU còn chạy (100% chỉ nên có
        # nghĩa "kết quả đã về tay"). Nhánh local tự báo 100 sau khi transcribe_pcm_words
        # trả về (dòng dưới) — nhánh Modal BỊ THIẾU bước này, nên trước đây đứng mãi ở
        # 99% dù đã xong thật, nhìn giống "hơi lâu". Bù nốt ở đây cho khớp nhánh local.
        if on_progress:
            on_progress(100)
        return words, time.perf_counter() - t1

    words, _full, _dur = transcribe_pcm_words(
        audio,
        vad_filter=settings.diarization_stt_vad,
        use_glossary_prompt=False,
        hotwords=hotwords,
        on_progress=on_progress,
    )
    if on_progress:
        on_progress(100)
    return words, time.perf_counter() - t1


def _run_diarize(
    audio: np.ndarray,
    *,
    num_speakers: int | None,
    cluster_threshold: float | None,
    on_progress: Callable[[int], None] | None = None,
) -> tuple[list[DiarizationSegment], float]:
    t0 = time.perf_counter()
    segs = diarize_audio(
        audio,
        SAMPLE_RATE,
        num_speakers=num_speakers,
        cluster_threshold=cluster_threshold,
        on_progress=on_progress,
    )
    if on_progress:
        on_progress(100)
    return segs, time.perf_counter() - t0


def diarize_and_transcribe(
    audio_path: str,
    *,
    num_speakers: int | None = None,
    cluster_threshold: float | None = None,
    hotwords: str | None = None,
    on_progress: Callable[[dict[str, int]], None] | None = None,
) -> DiarizeSTTResult:
    """Diarize ∥ PhoWhisper → gán speaker theo word timestamps.

    `STT_BACKEND=modal`: cả hai bước chạy trên Modal (GPU+CPU trong container).
    `STT_BACKEND=local`: STT + sherpa tại máy này.
    """
    settings = get_settings()
    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy: {audio_path}")

    if settings.stt_backend == "modal":
        from src.services.stt_modal import diarize_and_transcribe_modal

        return diarize_and_transcribe_modal(
            str(path),
            num_speakers=num_speakers,
            cluster_threshold=cluster_threshold,
            hotwords=hotwords,
            on_progress=on_progress,
        )

    if not models_ready():
        raise FileNotFoundError(
            "Chưa có model diarization. Chạy scripts/download_diarization_models.ps1"
        )

    audio = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    audio_dur = len(audio) / SAMPLE_RATE

    # Nạp sẵn model để thời gian nạp không bị tính nhầm vào stt_s.
    get_whisper_model()

    # Hai callback dưới đây chạy ở HAI LUỒNG KHÁC NHAU. Chúng chỉ được ghi vào dict có
    # khoá, tuyệt đối không đụng DB: SQLAlchemy Session không thread-safe, hai luồng cùng
    # commit là hỏng session. Luồng chính (đang rảnh vì chờ future) mới là nơi đẩy số ra
    # ngoài qua `on_progress`, nên phía gọi chỉ nhận cập nhật từ đúng một luồng.
    tien_do = {"stt": 0, "diarize": 0}
    khoa = threading.Lock()

    def _dat(ten: str):
        def ghi(pt: int) -> None:
            with khoa:
                tien_do[ten] = pt

        return ghi

    def _bao_ra_ngoai() -> None:
        if on_progress:
            with khoa:
                on_progress(dict(tien_do))

    parallel = False
    use_parallel = bool(settings.diarization_parallel)
    wall0 = time.perf_counter()
    if use_parallel:
        parallel = True
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_diar = pool.submit(
                _run_diarize,
                audio,
                num_speakers=num_speakers,
                cluster_threshold=cluster_threshold,
                on_progress=_dat("diarize"),
            )
            fut_stt = pool.submit(
                _stt_words,
                audio,
                str(path),
                _dat("stt"),
                hotwords,
            )

            # Thay vì .result() chặn thẳng: chờ theo nhịp 2s để còn đẩy tiến độ ra ngoài.
            cho_xong = [fut_diar, fut_stt]
            while True:
                _xong, con_lai = wait(cho_xong, timeout=2)
                _bao_ra_ngoai()
                if not con_lai:
                    break

            diar_segs, diarize_s = fut_diar.result()
            words, stt_s = fut_stt.result()
    else:
        diar_segs, diarize_s = _run_diarize(
            audio,
            num_speakers=num_speakers,
            cluster_threshold=cluster_threshold,
            on_progress=_dat("diarize"),
        )
        _bao_ra_ngoai()
        words, stt_s = _stt_words(audio, str(path), _dat("stt"), hotwords)
        _bao_ra_ngoai()
    wall_s = time.perf_counter() - wall0

    turns = _assign_words_to_turns(
        words,
        diar_segs,
        merge_gap_s=max(settings.diarization_merge_gap_s, 0.5),
    )

    return DiarizeSTTResult(
        turns=turns,
        diarization=diar_segs,
        audio_duration_s=audio_dur,
        diarize_s=diarize_s,
        stt_s=stt_s,
        wall_s=wall_s,
        mode="align",
        parallel=parallel,
    )


def write_turns_json(path: str | Path, turns: list[SpeakerTurn] | list[dict]) -> Path:
    import json

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = [t.to_dict() if isinstance(t, SpeakerTurn) else t for t in turns]
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
