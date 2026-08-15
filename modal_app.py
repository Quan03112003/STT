"""PhoWhisper (GPU) + sherpa diarization (CPU) trên Modal — pipeline voice đầy đủ.

    modal deploy modal_app.py
    modal run modal_app.py --audio data/mock/hop.mp3

Độc lập với `src/`: image chỉ cần faster-whisper + sherpa-onnx + numpy.
"""

from __future__ import annotations

import tarfile
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import modal
import noisereduce as nr
import numpy as np
from scipy.signal import butter, sosfilt

CUDA_IMAGE = "nvidia/cuda:12.6.2-cudnn-runtime-ubuntu22.04"
MODEL = "diepho/PhoWhisper-medium-ct2"
GPU = "T4"
SAMPLE_RATE = 16000
TARGET_SPEECH_RMS_DB = -20.0
MAX_STT_GAIN_DB = 12.0
MAX_STT_ATTENUATION_DB = 6.0
PEAK_CEILING_DB = -1.0
NOISE_FLOOR_THRESHOLD_DB = -38.0
SPEECH_LOW_HZ = 80
SPEECH_HIGH_HZ = 7600
MEETING_VAD_PARAMETERS = {
    "threshold": 0.45,
    "neg_threshold": 0.35,
    "min_speech_duration_ms": 200,
    "min_silence_duration_ms": 500,
    "speech_pad_ms": 250,
}
MEETING_INITIAL_PROMPT = (
    "Biên bản cuộc họp tiếng Việt đa ngành, ghi nguyên văn tên người, tổ chức, địa danh, "
    "mã hồ sơ và thuật ngữ chuyên ngành. Cách ghi số: ngày 14/8/2026, lúc 9:30, "
    "57,8 km, 29.586 tỷ đồng, 99%, gói J3-1, XL-NG51, quốc lộ 51."
)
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


def _tai_whisper() -> None:
    from faster_whisper import WhisperModel

    WhisperModel(MODEL, device="cpu", compute_type="int8")


def _tai_diarization() -> None:
    out = Path(DIAR_DIR)
    out.mkdir(parents=True, exist_ok=True)
    emb = Path(EMB_MODEL)
    if not emb.is_file():
        urllib.request.urlretrieve(EMB_URL, emb)
    seg = Path(SEG_MODEL)
    if not seg.is_file():
        archive = out / "seg.tar.bz2"
        urllib.request.urlretrieve(SEG_URL, archive)
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(out)
        archive.unlink(missing_ok=True)


image = (
    modal.Image.from_registry(CUDA_IMAGE, add_python="3.11")
    .pip_install(
        "faster-whisper>=1.1.0",
        "sherpa-onnx>=1.10.0",
        "noisereduce>=3.0.3",
        "numpy",
        "scipy",
    )
    .run_function(_tai_whisper)
    .run_function(_tai_diarization)
)

app = modal.App("p034-stt-gpu", image=image)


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


def _assign_turns(words: list[dict], diar: list[dict], merge_gap_s: float) -> list[dict]:
    if not words:
        return []
    labeled = []
    for w in words:
        mid = (float(w["start"]) + float(w["end"])) / 2
        sp = _speaker_at(mid, diar) or _nearest_speaker(mid, diar)
        labeled.append((sp, w))

    turns: list[dict] = []
    cur_sp, buf = labeled[0][0], [labeled[0][1]["text"]]
    t0, t1 = float(labeled[0][1]["start"]), float(labeled[0][1]["end"])
    for sp, w in labeled[1:]:
        ws, we = float(w["start"]), float(w["end"])
        if sp == cur_sp and (ws - t1) <= merge_gap_s:
            buf.append(w["text"])
            t1 = max(t1, we)
            continue
        text = " ".join(x for x in buf if x).strip()
        if text:
            turns.append(
                {
                    "speaker": cur_sp,
                    "text": text,
                    "start": t0,
                    "duration": max(0.0, t1 - t0),
                }
            )
        cur_sp, buf, t0, t1 = sp, [w["text"]], ws, we
    text = " ".join(x for x in buf if x).strip()
    if text:
        turns.append(
            {
                "speaker": cur_sp,
                "text": text,
                "start": t0,
                "duration": max(0.0, t1 - t0),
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


@app.cls(gpu=GPU, image=image, scaledown_window=300, timeout=7200)
class PhoWhisperGPU:
    @modal.enter()
    def nap(self) -> None:
        import sherpa_onnx
        from faster_whisper import WhisperModel

        t0 = time.perf_counter()
        self.model = WhisperModel(MODEL, device="cuda", compute_type="int8_float16")
        self.t_nap = time.perf_counter() - t0
        self.so_lan_goi = 0

        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=SEG_MODEL
                ),
                num_threads=4,
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=EMB_MODEL,
                num_threads=4,
            ),
            clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=0.72),
            min_duration_on=0.4,
            min_duration_off=0.6,
        )
        if not config.validate():
            raise RuntimeError("cấu hình diarization Modal không hợp lệ")
        self._diar_base = config

    def _engine(self, num_speakers: int, threshold: float):
        import sherpa_onnx

        n = num_speakers if num_speakers and num_speakers >= 1 else -1
        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=self._diar_base.segmentation,
            embedding=self._diar_base.embedding,
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=n,
                threshold=threshold,
            ),
            min_duration_on=0.4,
            min_duration_off=0.6,
        )
        return sherpa_onnx.OfflineSpeakerDiarization(config)

    def _chay_stt(self, audio, beam_size: int, on_pt):
        t0 = time.perf_counter()
        segments, _ = self.model.transcribe(
            prepare_audio_for_stt(audio),
            language="vi",
            vad_filter=True,
            vad_parameters=dict(MEETING_VAD_PARAMETERS),
            beam_size=beam_size,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.5,
            compression_ratio_threshold=2.4,
            word_timestamps=True,
            initial_prompt=MEETING_INITIAL_PROMPT,
        )
        do_dai = len(audio) / SAMPLE_RATE
        words = []
        moc = -1
        for s in segments:
            if _segment_is_reliable(s):
                for w in s.words or []:
                    words.append(
                        {
                            "text": w.word.strip(),
                            "start": float(w.start),
                            "end": float(w.end),
                        }
                    )
            if do_dai > 0 and on_pt:
                pt = min(99, int(float(s.end) * 100 / do_dai))
                if pt > moc:
                    moc = pt
                    on_pt(pt)
        return words, do_dai, time.perf_counter() - t0

    def _chay_diarize(self, audio, num_speakers: int, threshold: float, merge_gap_s: float, on_pt):
        t0 = time.perf_counter()
        engine = self._engine(num_speakers, threshold)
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
            if float(r.end) - float(r.start) >= 0.4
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

    def _chay(self, audio_bytes: bytes, beam_size: int):
        from faster_whisper.audio import decode_audio

        lan_dau = self.so_lan_goi == 0
        self.so_lan_goi += 1
        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name
        t0 = time.perf_counter()
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
        stt_audio = prepare_audio_for_stt(audio)
        t_decode = time.perf_counter() - t0
        do_dai = len(audio) / SAMPLE_RATE
        t0 = time.perf_counter()
        words = []
        moc = -1
        segments, _ = self.model.transcribe(
            stt_audio,
            language="vi",
            vad_filter=True,
            vad_parameters=dict(MEETING_VAD_PARAMETERS),
            beam_size=beam_size,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.5,
            compression_ratio_threshold=2.4,
            word_timestamps=True,
            initial_prompt=MEETING_INITIAL_PROMPT,
        )
        for s in segments:
            if _segment_is_reliable(s):
                for w in s.words or []:
                    words.append(
                        {"text": w.word.strip(), "start": float(w.start), "end": float(w.end)}
                    )
            if do_dai > 0:
                pt = min(99, int(float(s.end) * 100 / do_dai))
                if pt > moc:
                    moc = pt
                    yield {"loai": "tien_do", "phan_tram": pt}
        t_gpu = time.perf_counter() - t0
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
        }

    def _pipeline(
        self,
        audio_bytes: bytes,
        beam_size: int,
        num_speakers: int,
        cluster_threshold: float,
        merge_gap_s: float,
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
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_stt = pool.submit(self._chay_stt, audio, beam_size, dat("stt"))
            fut_diar = pool.submit(
                self._chay_diarize,
                audio,
                num_speakers,
                cluster_threshold,
                merge_gap_s,
                dat("diarize"),
            )
            # Stream progress while waiting
            while not (fut_stt.done() and fut_diar.done()):
                with khoa:
                    yield {
                        "loai": "tien_do",
                        "stt": tien_do["stt"],
                        "diarize": tien_do["diarize"],
                    }
                time.sleep(0.4)
            words, audio_dur, stt_s = fut_stt.result()
            diar, diarize_s = fut_diar.result()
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
            "container_lanh": lan_dau,
            "gpu": GPU,
            "t_nap_model_s": self.t_nap if lan_dau else 0.0,
        }

    @modal.method()
    def transcribe(self, audio_bytes: bytes, beam_size: int = 5) -> dict:
        for buoc in self._chay(audio_bytes, beam_size):
            if buoc["loai"] == "ket_qua":
                return buoc
        raise RuntimeError("không nhận được kết quả")

    @modal.method()
    def transcribe_stream(self, audio_bytes: bytes, beam_size: int = 5):
        yield from self._chay(audio_bytes, beam_size)

    @modal.method()
    def pipeline_stream(
        self,
        audio_bytes: bytes,
        beam_size: int = 5,
        num_speakers: int = -1,
        cluster_threshold: float = 0.72,
        merge_gap_s: float = 0.8,
    ):
        yield from self._pipeline(
            audio_bytes,
            beam_size,
            num_speakers,
            cluster_threshold,
            merge_gap_s,
        )


@app.local_entrypoint()
def main(audio: str, beam_size: int = 5, lan: int = 1) -> None:
    du_lieu = Path(audio).read_bytes()
    print(f"file: {audio} · {len(du_lieu) / 1024 / 1024:.1f} MB · beam={beam_size}\n")
    may = PhoWhisperGPU()
    for i in range(1, lan + 1):
        t0 = time.perf_counter()
        kq = None
        for buoc in may.pipeline_stream.remote_gen(du_lieu, beam_size=beam_size):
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
