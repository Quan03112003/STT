"""Replay fixed local audio through controlled realtime-ASR configurations.

The harness never writes application data. It separates 1-second transport from
utterance boundaries, reports VAD/STT/quality metrics, and can run a one-variable A/B
matrix without editing production business logic.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import mean

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.services.live_transcript_stability import is_suspicious_repetition  # noqa: E402
from src.services.streaming_asr_config import (  # noqa: E402
    StreamingASRConfig,
    load_streaming_asr_config,
    with_benchmark_variant,
)
from src.services.streaming_asr_quality import (  # noqa: E402
    ASRResult,
    coerce_asr_result,
    evaluate_asr_quality,
)
from src.services.streaming_vad import detect_streaming_speech  # noqa: E402

SAMPLE_RATE = 16_000
_LOCAL_MODEL = None


@dataclass(frozen=True)
class ReplayCase:
    case_id: str
    category: str
    expected_speech: bool
    path: str | None = None
    start_ms: int = 0
    duration_ms: int | None = None
    generator: str | None = None
    gold: str | None = None
    enabled: bool = True


@dataclass
class CaseMetrics:
    case_id: str
    category: str
    expected_speech: bool
    transcript: str = ""
    stt_calls: int = 0
    audio_seconds_processed: float = 0.0
    real_speech_seconds: float = 0.0
    hallucinated_utterances: int = 0
    repetition_count: int = 0
    first_trustworthy_partial_ms: float | None = None
    speech_end_to_final_ms: float | None = None
    wer: float | None = None
    cer: float | None = None
    inference_wall_ms: list[float] = field(default_factory=list)
    backend_gpu_ms: list[float] = field(default_factory=list)
    backend_model_load_ms: list[float] = field(default_factory=list)
    backend_container_cold: list[bool] = field(default_factory=list)


def _edit_distance(left: list[str], right: list[str]) -> int:
    previous = list(range(len(right) + 1))
    for i, left_item in enumerate(left, 1):
        current = [i]
        for j, right_item in enumerate(right, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[j] + 1,
                    previous[j - 1] + (left_item != right_item),
                )
            )
        previous = current
    return previous[-1]


def error_rate(reference: str, hypothesis: str, *, characters: bool = False) -> float:
    if characters:
        ref = list("".join(reference.casefold().split()))
        hyp = list("".join(hypothesis.casefold().split()))
    else:
        ref = reference.casefold().split()
        hyp = hypothesis.casefold().split()
    return _edit_distance(ref, hyp) / max(1, len(ref))


def _generated_audio(case: ReplayCase) -> np.ndarray:
    duration_ms = case.duration_ms or 10_000
    count = round(duration_ms * SAMPLE_RATE / 1000)
    rng = np.random.default_rng(abs(hash(case.case_id)) % (2**32))
    if case.generator == "silence":
        return np.zeros(count, dtype=np.float32)
    if case.generator == "room_noise":
        noise = rng.normal(0, 0.018, count)
        hum = 0.012 * np.sin(2 * np.pi * 50 * np.arange(count) / SAMPLE_RATE)
        return np.asarray(noise + hum, dtype=np.float32)
    if case.generator == "keyboard":
        audio = rng.normal(0, 0.006, count).astype(np.float32)
        for start in range(SAMPLE_RATE // 2, count, SAMPLE_RATE):
            end = min(count, start + 320)
            audio[start:end] += np.hanning(end - start).astype(np.float32) * 0.5
        return np.clip(audio, -1.0, 1.0)
    raise ValueError(f"Unsupported generator for {case.case_id}: {case.generator}")


def load_case_audio(case: ReplayCase) -> np.ndarray:
    if case.generator:
        return _generated_audio(case)
    if not case.path:
        raise ValueError(f"Case {case.case_id} has no path or generator")
    from faster_whisper.audio import decode_audio

    path = Path(case.path)
    if not path.is_absolute():
        path = ROOT / path
    audio = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
    start = round(case.start_ms * SAMPLE_RATE / 1000)
    end = (
        start + round(case.duration_ms * SAMPLE_RATE / 1000)
        if case.duration_ms is not None
        else len(audio)
    )
    return np.asarray(audio[start:end], dtype=np.float32)


def _wav_bytes(audio: np.ndarray) -> bytes:
    import io
    import wave

    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())
    return buffer.getvalue()


def modal_transcriber(config: StreamingASRConfig) -> Callable[[np.ndarray], ASRResult]:
    import modal
    from src.config import get_settings

    settings = get_settings()
    cls = modal.Cls.from_name(
        settings.modal_app_name,
        settings.modal_class_name,
        environment_name=settings.modal_environment,
    )
    worker = cls()

    def transcribe(audio: np.ndarray) -> ASRResult:
        result = None
        for event in worker.transcribe_stream.remote_gen(
            _wav_bytes(audio),
            beam_size=config.decoder.beam_size,
            hotwords=config.decoder.hotwords,
            language=config.decoder.language,
            streaming_profile=True,
            task=config.decoder.task,
            temperature=config.decoder.temperature,
            condition_on_previous_text=config.decoder.condition_on_previous_text,
            no_speech_threshold=config.decoder.no_speech_threshold,
            log_prob_threshold=config.decoder.log_prob_threshold,
            compression_ratio_threshold=config.decoder.compression_ratio_threshold,
            repetition_penalty=config.decoder.repetition_penalty,
            no_repeat_ngram_size=config.decoder.no_repeat_ngram_size,
        ):
            if event.get("loai") == "ket_qua":
                result = event
        if result is None:
            raise RuntimeError("Modal returned no PhoWhisper result")
        return coerce_asr_result(result)

    return transcribe


def dry_transcriber(_config: StreamingASRConfig) -> Callable[[np.ndarray], ASRResult]:
    return lambda _audio: ASRResult("")


def local_transcriber(config: StreamingASRConfig) -> Callable[[np.ndarray], ASRResult]:
    """Run the same conservative decoder locally; no meeting audio leaves the machine."""
    global _LOCAL_MODEL
    if _LOCAL_MODEL is None:
        from faster_whisper import WhisperModel

        from src.config import get_settings

        settings = get_settings()
        _LOCAL_MODEL = WhisperModel(
            settings.whisper_model_size,
            device="cpu",
            compute_type="int8",
            cpu_threads=settings.whisper_cpu_threads,
        )

    def transcribe(audio: np.ndarray) -> ASRResult:
        segments, _ = _LOCAL_MODEL.transcribe(
            audio,
            language=config.decoder.language,
            task=config.decoder.task,
            vad_filter=False,
            beam_size=config.decoder.beam_size,
            temperature=config.decoder.temperature,
            condition_on_previous_text=config.decoder.condition_on_previous_text,
            no_speech_threshold=config.decoder.no_speech_threshold,
            log_prob_threshold=config.decoder.log_prob_threshold,
            compression_ratio_threshold=config.decoder.compression_ratio_threshold,
            repetition_penalty=config.decoder.repetition_penalty,
            no_repeat_ngram_size=config.decoder.no_repeat_ngram_size,
            word_timestamps=True,
            initial_prompt=None,
            hotwords=config.decoder.hotwords or None,
        )
        words = []
        qualities = []
        for segment in segments:
            qualities.append(
                {
                    "no_speech_prob": float(segment.no_speech_prob),
                    "avg_logprob": float(segment.avg_logprob),
                    "compression_ratio": float(segment.compression_ratio),
                }
            )
            words.extend(
                {
                    "text": word.word.strip(),
                    "start": float(word.start),
                    "end": float(word.end),
                    "probability": float(word.probability),
                }
                for word in (segment.words or [])
                if word.word.strip()
            )
        return coerce_asr_result(
            {
                "text": " ".join(word["text"] for word in words),
                "words": words,
                "quality": {
                    "no_speech_prob": max(
                        (item["no_speech_prob"] for item in qualities), default=None
                    ),
                    "avg_logprob": min(
                        (item["avg_logprob"] for item in qualities), default=None
                    ),
                    "compression_ratio": max(
                        (item["compression_ratio"] for item in qualities), default=None
                    ),
                },
            }
        )

    return transcribe


def replay_case(
    case: ReplayCase,
    config: StreamingASRConfig,
    transcribe: Callable[[np.ndarray], ASRResult],
) -> CaseMetrics:
    audio = load_case_audio(case)
    chunk_samples = round(config.transport_chunk_ms * SAMPLE_RATE / 1000)
    metrics = CaseMetrics(case.case_id, case.category, case.expected_speech)
    utterance: list[np.ndarray] = []
    previous = ""
    stable = ""
    speech_ms = 0
    trailing_ms = 0
    last_partial_speech_ms = 0
    utterance_started_ms = 0
    final_texts: list[str] = []

    def infer(is_final: bool, cursor_ms: int) -> None:
        nonlocal previous, stable, last_partial_speech_ms
        full = np.concatenate(utterance)
        max_partial = round(config.partial.max_context_ms * SAMPLE_RATE / 1000)
        inference_audio = full if is_final else full[-max_partial:]
        started = time.perf_counter()
        result = transcribe(inference_audio)
        elapsed_ms = (time.perf_counter() - started) * 1000
        metrics.inference_wall_ms.append(elapsed_ms)
        if result.raw.get("t_gpu_s") is not None:
            metrics.backend_gpu_ms.append(float(result.raw["t_gpu_s"]) * 1000)
        if result.raw.get("t_nap_model_s") is not None:
            metrics.backend_model_load_ms.append(
                float(result.raw["t_nap_model_s"]) * 1000
            )
        if result.raw.get("container_lanh") is not None:
            metrics.backend_container_cold.append(bool(result.raw["container_lanh"]))
        metrics.stt_calls += 1
        metrics.audio_seconds_processed += len(inference_audio) / SAMPLE_RATE
        decision = evaluate_asr_quality(
            result,
            previous_text=previous,
            speech_context_seconds=speech_ms / 1000,
            speech_ratio=speech_ms / max(1, len(full) * 1000 / SAMPLE_RATE),
            is_final=is_final,
            config=config,
        )
        if result.text:
            previous = result.text
        if decision.state == "stable_partial":
            stable = decision.text
            latency = cursor_ms - utterance_started_ms + elapsed_ms
            if metrics.first_trustworthy_partial_ms is None:
                metrics.first_trustworthy_partial_ms = latency
        if is_final:
            final_text = decision.text if decision.state == "final" else stable
            if final_text:
                final_texts.append(final_text)
                metrics.repetition_count += int(is_suspicious_repetition(final_text))
            metrics.speech_end_to_final_ms = trailing_ms + elapsed_ms
        last_partial_speech_ms = speech_ms

    cursor_ms = 0
    for offset in range(0, len(audio), chunk_samples):
        chunk = audio[offset : offset + chunk_samples]
        chunk_ms = round(len(chunk) * 1000 / SAMPLE_RATE)
        evidence = detect_streaming_speech(
            chunk, sample_rate=SAMPLE_RATE, config=config.vad
        )
        if evidence.is_speech:
            if not utterance:
                utterance_started_ms = cursor_ms
            utterance.append(chunk)
            speech_ms += evidence.speech_duration_ms
            metrics.real_speech_seconds += evidence.speech_duration_ms / 1000
            trailing_ms = evidence.trailing_silence_ms
        elif utterance:
            trailing_ms += chunk_ms

        if utterance and trailing_ms >= config.vad.end_of_speech_silence_ms:
            infer(True, cursor_ms + chunk_ms)
            utterance = []
            previous = stable = ""
            speech_ms = trailing_ms = last_partial_speech_ms = 0
        elif (
            utterance
            and speech_ms >= config.partial.min_context_ms
            and speech_ms - last_partial_speech_ms >= config.partial.update_interval_ms
        ):
            infer(False, cursor_ms + chunk_ms)
        cursor_ms += chunk_ms
    if utterance:
        infer(True, cursor_ms)

    metrics.transcript = " ".join(final_texts)
    metrics.hallucinated_utterances = int(
        not case.expected_speech and bool(metrics.transcript)
    )
    if case.gold:
        metrics.wer = error_rate(case.gold, metrics.transcript)
        metrics.cer = error_rate(case.gold, metrics.transcript, characters=True)
    return metrics


def summarize(profile: str, cases: list[CaseMetrics]) -> dict:
    speech_cases = [case for case in cases if case.expected_speech]
    non_speech = [case for case in cases if not case.expected_speech]
    wer = [case.wer for case in cases if case.wer is not None]
    cer = [case.cer for case in cases if case.cer is not None]
    real_speech = sum(case.real_speech_seconds for case in cases)
    processed = sum(case.audio_seconds_processed for case in cases)
    return {
        "profile": profile,
        "cases": [asdict(case) for case in cases],
        "aggregate": {
            "wer": mean(wer) if wer else None,
            "cer": mean(cer) if cer else None,
            "hallucinated_utterance_count": sum(
                case.hallucinated_utterances for case in cases
            ),
            "silence_false_positive_rate": (
                sum(bool(case.transcript) for case in non_speech) / len(non_speech)
                if non_speech
                else None
            ),
            "speech_false_negative_rate": (
                sum(not bool(case.transcript) for case in speech_cases) / len(speech_cases)
                if speech_cases
                else None
            ),
            "repetition_count": sum(case.repetition_count for case in cases),
            "modal_calls": sum(case.stt_calls for case in cases),
            "audio_seconds_processed": round(processed, 3),
            "real_speech_seconds": round(real_speech, 3),
            "stt_reprocess_ratio": round(processed / real_speech, 3)
            if real_speech
            else 0.0,
            "first_trustworthy_partial_ms": [
                case.first_trustworthy_partial_ms
                for case in cases
                if case.first_trustworthy_partial_ms is not None
            ],
            "speech_end_to_final_ms": [
                case.speech_end_to_final_ms
                for case in cases
                if case.speech_end_to_final_ms is not None
            ],
        },
    }


def load_manifest(path: Path) -> list[ReplayCase]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [ReplayCase(**item) for item in payload["cases"] if item.get("enabled", True)]


def matrix(config: StreamingASRConfig) -> list[tuple[str, StreamingASRConfig]]:
    return [
        ("reference", config),
        ("beam_1", with_benchmark_variant(config, beam_size=1)),
        (
            "condition_previous_true",
            with_benchmark_variant(config, condition_on_previous_text=True),
        ),
        ("rms_vad", with_benchmark_variant(config, vad_engine="rms")),
        (
            "partial_1000ms",
            with_benchmark_variant(config, partial_min_context_ms=1000),
        ),
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--backend", choices=("modal", "local", "dry"), default="dry")
    parser.add_argument("--matrix", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    config = load_streaming_asr_config()
    profiles = matrix(config) if args.matrix else [("reference", config)]
    cases = load_manifest(args.manifest)
    results = []
    for profile_name, profile in profiles:
        transcriber_factory = {
            "modal": modal_transcriber,
            "local": local_transcriber,
            "dry": dry_transcriber,
        }[args.backend]
        transcriber = transcriber_factory(profile)
        case_results = [replay_case(case, profile, transcriber) for case in cases]
        results.append(summarize(profile_name, case_results))
    payload = {
        "backend": args.backend,
        "manifest": str(args.manifest),
        "profiles": results,
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
