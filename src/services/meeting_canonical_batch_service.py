"""Incremental, quality-oriented PhoWhisper batches for an active meeting.

MediaRecorder timeslices after the first blob are WebM continuation bytes.  We
therefore reconstruct the ordered durable prefix before decoding PCM and never
send an individual continuation fragment to PhoWhisper.  Batch state is stored
as deterministic JSON sidecars plus Redis locks, avoiding a database migration.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from rq.exceptions import InvalidJobOperation
from sqlalchemy import delete

from src.db.models import Meeting, TranscriptSegment
from src.db.session import SessionLocal
from src.queue import get_queue, get_redis
from src.services.diarization import DiarizationSegment, diarize_audio, models_ready
from src.services.offline_speaker_registry import MeetingSpeakerRegistry
from src.services.speaker_embedding import SpeakerEmbeddingExtractor

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
RECORDING_ROOT = Path("data/meeting_recordings")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().casefold() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class CanonicalBatchConfig:
    enabled: bool = True
    min_ms: int = 20_000
    target_ms: int = 28_000
    soft_max_ms: int = 35_000
    hard_max_ms: int = 40_000
    forced_overlap_ms: int = 1_500
    min_boundary_silence_ms: int = 300
    diarization_enabled: bool = True
    diarization_cluster_threshold: float = 0.80
    speaker_match_threshold: float = 0.60
    transcript_silence_gap_ms: int = 700


def load_canonical_batch_config() -> CanonicalBatchConfig:
    return CanonicalBatchConfig(
        enabled=_env_bool("CANONICAL_BACKGROUND_ENABLED", True),
        min_ms=int(os.getenv("CANONICAL_BATCH_MIN_MS", "20000")),
        target_ms=int(os.getenv("CANONICAL_BATCH_TARGET_MS", "28000")),
        soft_max_ms=int(os.getenv("CANONICAL_BATCH_SOFT_MAX_MS", "35000")),
        hard_max_ms=int(os.getenv("CANONICAL_BATCH_HARD_MAX_MS", "40000")),
        forced_overlap_ms=int(os.getenv("CANONICAL_FORCED_OVERLAP_MS", "1500")),
        min_boundary_silence_ms=int(
            os.getenv("CANONICAL_MIN_BOUNDARY_SILENCE_MS", "300")
        ),
        diarization_enabled=_env_bool("CANONICAL_DIARIZATION_ENABLED", True),
        diarization_cluster_threshold=float(
            os.getenv("CANONICAL_DIARIZATION_CLUSTER_THRESHOLD", "0.80")
        ),
        speaker_match_threshold=float(
            os.getenv("CANONICAL_SPEAKER_MATCH_THRESHOLD", "0.60")
        ),
        transcript_silence_gap_ms=int(
            os.getenv("CANONICAL_TRANSCRIPT_SILENCE_GAP_MS", "700")
        ),
    )


_speaker_extractor = SpeakerEmbeddingExtractor()


def _segments_dir(meeting_id: uuid.UUID) -> Path:
    return RECORDING_ROOT / str(meeting_id) / "segments"


def _batch_dir(meeting_id: uuid.UUID) -> Path:
    return RECORDING_ROOT / str(meeting_id) / "canonical_batches"


def _batch_path(meeting_id: uuid.UUID, index: int) -> Path:
    return _batch_dir(meeting_id) / f"{index:06d}.json"


def _speaker_registry_path(meeting_id: uuid.UUID) -> Path:
    return _batch_dir(meeting_id) / "speaker-registry.json"


def _load_speaker_registry(
    meeting_id: uuid.UUID,
    *,
    threshold: float,
) -> MeetingSpeakerRegistry:
    path = _speaker_registry_path(meeting_id)
    if not path.is_file():
        return MeetingSpeakerRegistry(threshold=threshold)
    try:
        return MeetingSpeakerRegistry.from_dict(
            json.loads(path.read_text(encoding="utf-8")),
            default_threshold=threshold,
        )
    except Exception:
        logger.exception("Invalid speaker registry meeting=%s", meeting_id)
        return MeetingSpeakerRegistry(threshold=threshold)


def _save_speaker_registry(
    meeting_id: uuid.UUID,
    registry: MeetingSpeakerRegistry,
) -> None:
    path = _speaker_registry_path(meeting_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(registry.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def _read_records(meeting_id: uuid.UUID) -> list[dict[str, Any]]:
    root = _batch_dir(meeting_id)
    if not root.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        if not path.stem.isdigit():
            continue
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            logger.exception("Invalid canonical batch sidecar meeting=%s path=%s", meeting_id, path)
    return records


def _write_record(meeting_id: uuid.UUID, record: dict[str, Any]) -> None:
    root = _batch_dir(meeting_id)
    root.mkdir(parents=True, exist_ok=True)
    path = _batch_path(meeting_id, int(record["batch_index"]))
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def _ordered_segments(meeting_id: uuid.UUID) -> tuple[list[Path], str | None]:
    segments = sorted(_segments_dir(meeting_id).glob("*.webm"))
    if not segments:
        return [], "no_segments"
    expected = [f"{index:06d}.webm" for index in range(len(segments))]
    if [path.name for path in segments] != expected:
        return segments, "segment_sequence_gap"
    return segments, None


def _ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError("FFmpeg is required for canonical batch decoding") from exc


def _decode_durable_prefix(meeting_id: uuid.UUID) -> tuple[np.ndarray, str]:
    segments, integrity_error = _ordered_segments(meeting_id)
    finalized_webm = RECORDING_ROOT / f"{meeting_id}.webm"
    if integrity_error and not (
        integrity_error == "no_segments" and finalized_webm.is_file()
    ):
        raise RuntimeError(integrity_error)
    root = _batch_dir(meeting_id)
    root.mkdir(parents=True, exist_ok=True)
    prefix = root / "durable-prefix.webm"
    wav_path = root / "durable-prefix.wav"
    digest = hashlib.sha256()
    with prefix.open("wb") as output:
        if segments:
            for segment in segments:
                content = segment.read_bytes()
                digest.update(content)
                output.write(content)
        else:
            content = finalized_webm.read_bytes()
            digest.update(content)
            output.write(content)
    result = subprocess.run(
        [
            _ffmpeg_executable(),
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(prefix),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            str(wav_path),
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0 or not wav_path.is_file():
        raise RuntimeError(f"prefix_decode_failed: {result.stderr[-400:].decode(errors='ignore')}")
    with wave.open(str(wav_path), "rb") as source:
        pcm = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    return pcm.astype(np.float32) / 32768.0, digest.hexdigest()


def _speech_intervals_ms(audio: np.ndarray) -> list[tuple[int, int]]:
    if not len(audio):
        return []
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    stamps = get_speech_timestamps(
        audio,
        VadOptions(
            threshold=0.45,
            neg_threshold=0.35,
            min_speech_duration_ms=200,
            min_silence_duration_ms=300,
            speech_pad_ms=0,
        ),
        sampling_rate=SAMPLE_RATE,
    )
    return [
        (round(int(item["start"]) * 1000 / SAMPLE_RATE),
         round(int(item["end"]) * 1000 / SAMPLE_RATE))
        for item in stamps
    ]


def choose_batch_boundary(
    *,
    cursor_ms: int,
    available_ms: int,
    speech_intervals: list[tuple[int, int]],
    final: bool,
    config: CanonicalBatchConfig,
) -> tuple[int, str, int] | None:
    """Return coverage end, split reason and input overlap."""
    remaining = available_ms - cursor_ms
    if remaining <= 0:
        return None
    if final and remaining <= config.target_ms:
        return available_ms, "end_meeting", 0
    if not final and remaining < config.min_ms:
        return None

    lower = cursor_ms + config.min_ms
    target = cursor_ms + config.target_ms
    upper = min(available_ms, cursor_ms + config.soft_max_ms)
    relevant = [
        (max(cursor_ms, start), min(available_ms, end))
        for start, end in speech_intervals
        if end > cursor_ms and start < available_ms
    ]
    boundaries: list[int] = []
    prior_end = cursor_ms
    for start, end in relevant:
        gap_start = prior_end
        gap_end = start
        if gap_end - gap_start >= config.min_boundary_silence_ms:
            midpoint = (gap_start + gap_end) // 2
            if lower <= midpoint <= upper:
                boundaries.append(midpoint)
        prior_end = max(prior_end, end)
    if available_ms - prior_end >= config.min_boundary_silence_ms:
        midpoint = (prior_end + available_ms) // 2
        if lower <= midpoint <= upper:
            boundaries.append(midpoint)
    if boundaries:
        return min(boundaries, key=lambda point: abs(point - target)), "silence", 0
    if remaining >= config.hard_max_ms:
        return cursor_ms + config.hard_max_ms, "hard_max", config.forced_overlap_ms
    if final:
        return available_ms, "end_meeting", 0
    return None


def _write_slice_wav(path: Path, audio: np.ndarray) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(SAMPLE_RATE)
        target.writeframes(pcm.tobytes())


def _run_batch_diarization(
    audio: np.ndarray,
    config: CanonicalBatchConfig,
) -> tuple[list[DiarizationSegment], dict[str, list[float]]]:
    """Diarize one canonical batch and extract one embedding per local cluster."""
    if not config.diarization_enabled:
        return [], {}
    if not models_ready():
        raise FileNotFoundError(
            "Thiếu model diarization; chạy scripts/download_diarization_models.ps1"
        )
    turns = diarize_audio(
        audio,
        sample_rate=SAMPLE_RATE,
        cluster_threshold=config.diarization_cluster_threshold,
        prune_speakers=False,
    )
    embeddings: dict[str, list[float]] = {}
    for local_speaker in sorted({turn.speaker for turn in turns}):
        clips = [
            audio[
                max(0, round(turn.start * SAMPLE_RATE)) :
                min(len(audio), max(0, round(turn.end * SAMPLE_RATE)))
            ]
            for turn in turns
            if turn.speaker == local_speaker
        ]
        clips = [clip for clip in clips if clip.size]
        if not clips:
            continue
        try:
            embeddings[local_speaker] = _speaker_extractor.trich_embedding(
                np.concatenate(clips),
                SAMPLE_RATE,
            )
        except (FileNotFoundError, RuntimeError, ValueError):
            logger.warning(
                "Cannot extract speaker embedding local_speaker=%s duration_s=%.3f",
                local_speaker,
                sum(len(clip) for clip in clips) / SAMPLE_RATE,
            )
    return turns, embeddings


def _speaker_for_word(
    word: dict[str, Any],
    turns: list[dict[str, Any]],
) -> str | None:
    if not turns:
        return None
    start_ms = int(word["start_ms"])
    end_ms = max(start_ms, int(word["end_ms"]))
    midpoint = (start_ms + end_ms) / 2
    overlapping = [
        (
            max(0, min(end_ms, int(turn["end_ms"])) - max(start_ms, int(turn["start_ms"]))),
            turn,
        )
        for turn in turns
    ]
    best_overlap, best_turn = max(overlapping, key=lambda item: item[0])
    if best_overlap > 0:
        return str(best_turn["speaker_id"])
    nearest = min(
        turns,
        key=lambda turn: min(
            abs(midpoint - int(turn["start_ms"])),
            abs(midpoint - int(turn["end_ms"])),
        ),
    )
    return str(nearest["speaker_id"])


def _apply_batch_diarization(
    meeting_id: uuid.UUID,
    record: dict[str, Any],
    *,
    turns: list[DiarizationSegment],
    embeddings: dict[str, list[float]],
    config: CanonicalBatchConfig,
) -> dict[str, Any]:
    """Map local clusters to stable meeting speakers and annotate timed words."""
    registry = _load_speaker_registry(
        meeting_id,
        threshold=config.speaker_match_threshold,
    )
    input_start_ms = int(record["input_start_ms"])
    local_to_stable: dict[str, str] = {}
    for local_speaker in sorted({turn.speaker for turn in turns}):
        embedding = embeddings.get(local_speaker)
        if embedding:
            local_to_stable[local_speaker] = registry.match_or_create(
                embedding,
                seen_ms=input_start_ms,
            )

    stable_turns = [
        {
            "start_ms": input_start_ms + round(turn.start * 1000),
            "end_ms": input_start_ms + round(turn.end * 1000),
            "speaker_id": local_to_stable.get(
                turn.speaker,
                f'UNRESOLVED_{int(record["batch_index"]):06d}_{turn.speaker}',
            ),
            "local_speaker": turn.speaker,
        }
        for turn in turns
    ]
    for word in record.get("words") or []:
        word["speaker_id"] = _speaker_for_word(word, stable_turns)

    record["diarization"] = stable_turns
    record["diarization_status"] = "DONE"
    record["diarization_speakers"] = len(
        {turn["speaker_id"] for turn in stable_turns}
    )
    record.pop("diarization_error", None)
    _save_speaker_registry(meeting_id, registry)
    _write_record(meeting_id, record)
    return record


def _retry_batch_diarization(
    meeting_id: uuid.UUID,
    record: dict[str, Any],
    config: CanonicalBatchConfig,
) -> dict[str, Any]:
    if not config.diarization_enabled or record.get("diarization_status") == "DONE":
        return record
    wav_path = _batch_dir(meeting_id) / f'{int(record["batch_index"]):06d}.wav'
    if not wav_path.is_file():
        return record
    with wave.open(str(wav_path), "rb") as source:
        pcm = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    audio = pcm.astype(np.float32) / 32768.0
    try:
        turns, embeddings = _run_batch_diarization(audio, config)
        return _apply_batch_diarization(
            meeting_id,
            record,
            turns=turns,
            embeddings=embeddings,
            config=config,
        )
    except Exception as exc:
        record["diarization_status"] = "FAILED"
        record["diarization_error"] = f"{type(exc).__name__}: {exc}"
        _write_record(meeting_id, record)
        logger.exception(
            "canonical_batch_diarization_failed meeting=%s batch=%s",
            meeting_id,
            record.get("batch_index"),
        )
        return record


def _transcribe_batch(
    meeting_id: uuid.UUID,
    *,
    batch_index: int,
    audio: np.ndarray,
    input_start_ms: int,
    coverage_start_ms: int,
    coverage_end_ms: int,
    split_reason: str,
    overlap_ms: int,
    prefix_hash: str,
) -> dict[str, Any]:
    from src.services.stt_modal import transcribe_file_modal

    config = load_canonical_batch_config()
    batch_dir = _batch_dir(meeting_id)
    batch_dir.mkdir(parents=True, exist_ok=True)
    wav_path = batch_dir / f"{batch_index:06d}.wav"
    _write_slice_wav(wav_path, audio)
    audio_hash = hashlib.sha256(wav_path.read_bytes()).hexdigest()
    existing_path = _batch_path(meeting_id, batch_index)
    if existing_path.is_file():
        existing = json.loads(existing_path.read_text(encoding="utf-8"))
        if existing.get("status") == "DONE" and existing.get("audio_hash") == audio_hash:
            return _retry_batch_diarization(meeting_id, existing, config)
        if existing.get("status") == "DONE":
            raise RuntimeError("canonical_batch_hash_changed")

    previous_attempts = 0
    retry_seconds = 0.0
    if existing_path.is_file():
        existing = json.loads(existing_path.read_text(encoding="utf-8"))
        previous_attempts = int(existing.get("attempts") or 0)
        retry_seconds = float(existing.get("retry_seconds") or 0)
        if existing.get("status") == "FAILED":
            retry_seconds += float(existing.get("audio_seconds_submitted") or 0)

    record: dict[str, Any] = {
        "meeting_id": str(meeting_id),
        "batch_index": batch_index,
        "batch_id": f"{meeting_id}:{batch_index}:{coverage_start_ms}:{coverage_end_ms}:{audio_hash[:16]}",
        "coverage_start_ms": coverage_start_ms,
        "coverage_end_ms": coverage_end_ms,
        "input_start_ms": input_start_ms,
        "input_end_ms": coverage_end_ms,
        "duration_ms": round(len(audio) * 1000 / SAMPLE_RATE),
        "overlap_ms": overlap_ms,
        "split_reason": split_reason,
        "audio_hash": audio_hash,
        "prefix_hash": prefix_hash,
        "status": "PROCESSING",
        "attempts": previous_attempts + 1,
        "retry_seconds": round(retry_seconds, 3),
        "audio_seconds_submitted": round(len(audio) / SAMPLE_RATE, 3),
        "words": [],
    }
    _write_record(meeting_id, record)
    speech = _speech_intervals_ms(audio)
    speech_ms = sum(max(0, end - start) for start, end in speech)
    record["speech_ratio"] = round(speech_ms / max(1, record["duration_ms"]), 4)
    if speech_ms == 0:
        record.update({
            "status": "DONE",
            "audio_seconds_submitted": 0.0,
            "execution_ms": 0.0,
            "cold_start": False,
            "words": [],
            "diarization": [],
            "diarization_status": "DONE" if config.diarization_enabled else "DISABLED",
            "diarization_speakers": 0,
        })
        _write_record(meeting_id, record)
        return record

    started = time.perf_counter()
    diarization_started = time.perf_counter()
    diarization_future = None
    try:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="canonical-dia") as pool:
            if config.diarization_enabled:
                diarization_future = pool.submit(_run_batch_diarization, audio, config)
            words, _text, duration_s, metrics = transcribe_file_modal(wav_path)
        record["words"] = [
            {
                "text": word.text,
                "start_ms": input_start_ms + round(word.start * 1000),
                "end_ms": input_start_ms + round(word.end * 1000),
                "confidence": word.confidence,
            }
            for word in words
        ]
        record.update({
            "status": "DONE",
            "audio_seconds_submitted": round(float(duration_s), 3),
            "execution_ms": round((time.perf_counter() - started) * 1000, 1),
            "gpu_execution_s": metrics.get("t_gpu_s"),
            "cold_start": bool(metrics.get("container_lanh")),
            "model": metrics.get("model"),
        })
        if diarization_future is None:
            record["diarization_status"] = "DISABLED"
            _write_record(meeting_id, record)
        else:
            try:
                turns, embeddings = diarization_future.result()
                record["diarization_execution_ms"] = round(
                    (time.perf_counter() - diarization_started) * 1000,
                    1,
                )
                _apply_batch_diarization(
                    meeting_id,
                    record,
                    turns=turns,
                    embeddings=embeddings,
                    config=config,
                )
            except Exception as diarization_exc:
                record["diarization_status"] = "FAILED"
                record["diarization_error"] = (
                    f"{type(diarization_exc).__name__}: {diarization_exc}"
                )
                _write_record(meeting_id, record)
                logger.exception(
                    "canonical_batch_diarization_failed meeting=%s batch=%s",
                    meeting_id,
                    batch_index,
                )
        return record
    except Exception as exc:
        record.update({
            "status": "FAILED",
            "error": str(exc),
            "execution_ms": round((time.perf_counter() - started) * 1000, 1),
        })
        _write_record(meeting_id, record)
        raise


def process_available_canonical_audio(
    meeting_id: uuid.UUID,
    *,
    final: bool = False,
) -> dict[str, Any]:
    """Process every complete adaptive window currently available."""
    config = load_canonical_batch_config()
    if not config.enabled:
        return {"enabled": False, "processed": 0}
    lock_key = f"meeting:{meeting_id}:canonical:lock"
    redis = get_redis()
    token = uuid.uuid4().hex
    acquired = bool(redis.set(lock_key, token, nx=True, ex=1800))
    if final and not acquired:
        deadline = time.monotonic() + float(
            os.getenv("CANONICAL_FINAL_LOCK_WAIT_SECONDS", "1800")
        )
        while time.monotonic() < deadline and not acquired:
            time.sleep(0.25)
            acquired = bool(redis.set(lock_key, token, nx=True, ex=1800))
    if not acquired:
        return {"enabled": True, "processed": 0, "busy": True}
    try:
        audio, prefix_hash = _decode_durable_prefix(meeting_id)
        available_ms = round(len(audio) * 1000 / SAMPLE_RATE)
        intervals = _speech_intervals_ms(audio)
        records = _read_records(meeting_id)
        if final and config.diarization_enabled:
            for record in records:
                if record.get("status") == "DONE":
                    _retry_batch_diarization(meeting_id, record, config)
            records = _read_records(meeting_id)
        done = [record for record in records if record.get("status") == "DONE"]
        cursor_ms = max((int(record["coverage_end_ms"]) for record in done), default=0)
        # A failed next batch owns its deterministic index and is retried in
        # place. DONE records are immutable and advance the logical cursor.
        next_index = max((int(record["batch_index"]) for record in done), default=-1) + 1
        processed = 0
        while True:
            boundary = choose_batch_boundary(
                cursor_ms=cursor_ms,
                available_ms=available_ms,
                speech_intervals=intervals,
                final=final,
                config=config,
            )
            if boundary is None:
                break
            end_ms, reason, overlap_ms = boundary
            input_start_ms = max(0, cursor_ms - overlap_ms)
            start_sample = round(input_start_ms * SAMPLE_RATE / 1000)
            end_sample = round(end_ms * SAMPLE_RATE / 1000)
            record = _transcribe_batch(
                meeting_id,
                batch_index=next_index,
                audio=audio[start_sample:end_sample],
                input_start_ms=input_start_ms,
                coverage_start_ms=cursor_ms,
                coverage_end_ms=end_ms,
                split_reason=reason,
                overlap_ms=cursor_ms - input_start_ms,
                prefix_hash=prefix_hash,
            )
            logger.info(
                "canonical_batch meeting=%s batch=%s start_ms=%s end_ms=%s "
                "split_reason=%s overlap_ms=%s audio_hash=%s status=%s execution_ms=%s",
                meeting_id, next_index, cursor_ms, end_ms, reason,
                record["overlap_ms"], record["audio_hash"], record["status"],
                record.get("execution_ms"),
            )
            cursor_ms = end_ms
            next_index += 1
            processed += 1
            if cursor_ms >= available_ms:
                break
        redis.hset(
            f"meeting:{meeting_id}:canonical:state",
            mapping={
                "available_audio_ms": str(available_ms),
                "completed_audio_ms": str(cursor_ms),
                "canonical_lag_seconds": str(round(max(0, available_ms - cursor_ms) / 1000, 3)),
                "updated_at_ms": str(round(time.time() * 1000)),
            },
        )
        return {
            "enabled": True,
            "processed": processed,
            "available_ms": available_ms,
            "completed_ms": cursor_ms,
            "canonical_lag_seconds": round(max(0, available_ms - cursor_ms) / 1000, 3),
        }
    finally:
        if redis.get(lock_key) in {token, token.encode()}:
            redis.delete(lock_key)


def process_available_canonical_audio_job(meeting_id: uuid.UUID) -> dict[str, Any]:
    try:
        result = process_available_canonical_audio(meeting_id)
        get_redis().hset(
            f"meeting:{meeting_id}:canonical:state",
            mapping={"last_error": ""},
        )
        return result
    except Exception as exc:
        get_redis().hset(
            f"meeting:{meeting_id}:canonical:state",
            mapping={"last_error": f"{type(exc).__name__}: {exc}"[:500]},
        )
        logger.exception("Background canonical batch failed meeting=%s; durable audio retained", meeting_id)
        raise


def enqueue_canonical_processing(meeting_id: uuid.UUID, segment_index: int) -> bool:
    if not load_canonical_batch_config().enabled:
        return False
    job_id = f"meeting-canonical-{meeting_id}-{segment_index:06d}"
    try:
        get_queue().enqueue(
            process_available_canonical_audio_job,
            meeting_id,
            job_id=job_id,
        )
        return True
    except InvalidJobOperation:
        return False
    except Exception:
        # Canonical acceleration must never make durable recording upload fail.
        logger.exception("Cannot enqueue canonical batch meeting=%s segment=%s", meeting_id, segment_index)
        return False


def validate_coverage(
    records: list[dict[str, Any]],
    expected_end_ms: int,
    *,
    tolerance_ms: int = 250,
) -> dict[str, Any]:
    done = sorted(
        (record for record in records if record.get("status") == "DONE"),
        key=lambda record: (int(record["coverage_start_ms"]), int(record["batch_index"])),
    )
    cursor = 0
    gaps: list[tuple[int, int]] = []
    duplicates: list[tuple[int, int]] = []
    for record in done:
        start = int(record["coverage_start_ms"])
        end = int(record["coverage_end_ms"])
        if start > cursor + tolerance_ms:
            gaps.append((cursor, start))
        elif start < cursor - tolerance_ms:
            duplicates.append((start, cursor))
        cursor = max(cursor, end)
    if expected_end_ms > cursor + tolerance_ms:
        gaps.append((cursor, expected_end_ms))
    return {
        "valid": bool(done) and not gaps and not duplicates and abs(cursor - expected_end_ms) <= tolerance_ms,
        "covered_end_ms": cursor,
        "expected_end_ms": expected_end_ms,
        "gaps": gaps,
        "duplicate_ranges": duplicates,
    }


def _normalized_token(text: str) -> str:
    return "".join(re.findall(r"[0-9a-zà-ỹđ]+", text.casefold(), flags=re.UNICODE))


def _merged_words(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for record in sorted(records, key=lambda item: int(item["batch_index"])):
        coverage_start = int(record["coverage_start_ms"])
        for word in record.get("words") or []:
            if int(word["end_ms"]) <= coverage_start:
                continue
            token = _normalized_token(str(word["text"]))
            duplicate = any(
                _normalized_token(str(prior["text"])) == token
                and abs(int(prior["start_ms"]) - int(word["start_ms"])) <= 1000
                for prior in merged[-12:]
            )
            if not duplicate:
                merged.append(word)
    return sorted(merged, key=lambda word: (int(word["start_ms"]), int(word["end_ms"])))


def _segments_from_words(
    words: list[dict[str, Any]],
    *,
    speaker_labels: dict[str, str] | None = None,
    silence_gap_ms: int = 700,
) -> list[tuple[int, int, str, str]]:
    """Cut transcript on speaker changes, real silence and readable text bounds."""
    output: list[tuple[int, int, str, str]] = []
    current: list[str] = []
    start_ms = end_ms = 0
    current_speaker_id: str | None = None

    def flush() -> None:
        nonlocal current
        if not current:
            return
        label = (speaker_labels or {}).get(
            current_speaker_id or "",
            "Đang xác định người nói…",
        )
        output.append((start_ms, end_ms, " ".join(current), label))
        current = []

    for word in words:
        text = str(word["text"]).strip()
        if not text:
            continue
        word_start_ms = int(word["start_ms"])
        speaker_id = str(word.get("speaker_id") or "") or None
        if current and (
            speaker_id != current_speaker_id
            or word_start_ms - end_ms >= silence_gap_ms
        ):
            flush()
        if not current:
            start_ms = word_start_ms
            current_speaker_id = speaker_id
        current.append(text)
        end_ms = max(start_ms, int(word["end_ms"]))
        if (
            text.endswith((".", "!", "?", "…"))
            or end_ms - start_ms >= 12_000
            or len(" ".join(current)) >= 240
        ):
            flush()
    flush()
    return output


def get_incremental_transcript_rows(meeting_id: uuid.UUID) -> list[dict[str, Any]]:
    """Read the current canonical draft for Plan B live/polling UI."""
    records = _read_records(meeting_id)
    words = _merged_words(records)
    config = load_canonical_batch_config()
    registry = _load_speaker_registry(
        meeting_id,
        threshold=config.speaker_match_threshold,
    )
    return [
        {
            "start_ms": start_ms,
            "end_ms": end_ms,
            "text": text,
            "speaker_label": speaker_label,
        }
        for start_ms, end_ms, text, speaker_label in _segments_from_words(
            words,
            speaker_labels=registry.labels(),
            silence_gap_ms=config.transcript_silence_gap_ms,
        )
    ]


def finalize_incremental_canonical(meeting_id: uuid.UUID) -> dict[str, Any]:
    """Flush tail, prove coverage, then atomically promote the canonical draft."""
    result = process_available_canonical_audio(meeting_id, final=True)
    if not result.get("enabled"):
        return {"enabled": False, "promoted": False}
    if result.get("busy"):
        return {
            "enabled": True,
            "promoted": False,
            "integrity": {"valid": False, "reason": "canonical_worker_busy"},
        }
    records = _read_records(meeting_id)
    coverage = validate_coverage(records, int(result["available_ms"]))
    if not coverage["valid"]:
        logger.error("canonical_integrity_failure meeting=%s coverage=%s", meeting_id, coverage)
        return {"enabled": True, "promoted": False, "integrity": coverage}
    words = _merged_words(records)
    config = load_canonical_batch_config()
    registry = _load_speaker_registry(
        meeting_id,
        threshold=config.speaker_match_threshold,
    )
    segments = _segments_from_words(
        words,
        speaker_labels=registry.labels(),
        silence_gap_ms=config.transcript_silence_gap_ms,
    )
    with SessionLocal() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            raise RuntimeError("meeting_missing")
        db.execute(delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id))
        for chunk_index, (start_ms, end_ms, text, speaker_label) in enumerate(segments):
            db.add(
                TranscriptSegment(
                    job_id=None,
                    meeting_id=meeting_id,
                    chunk_index=chunk_index,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text_raw=text,
                    text_cleaned=None,
                    speaker_label=speaker_label,
                )
            )
        db.commit()
    current_submitted = sum(float(record.get("audio_seconds_submitted") or 0) for record in records)
    retry_seconds = sum(float(record.get("retry_seconds") or 0) for record in records)
    total_submitted = current_submitted + retry_seconds
    overlap_seconds = sum(float(record.get("overlap_ms") or 0) for record in records) / 1000
    duration_seconds = int(result["available_ms"]) / 1000
    metrics = {
        "meeting_duration_seconds": round(duration_seconds, 3),
        "invocations": sum(1 for record in records if record.get("audio_seconds_submitted")),
        "audio_seconds_submitted": round(total_submitted, 3),
        "overlap_seconds": round(overlap_seconds, 3),
        "retry_seconds": round(retry_seconds, 3),
        "gpu_audio_factor": round(total_submitted / max(duration_seconds, 0.001), 4),
        "cold_calls": sum(bool(record.get("cold_start")) for record in records),
        "warm_calls": sum(record.get("cold_start") is False and bool(record.get("audio_seconds_submitted")) for record in records),
        "diarization_complete": all(
            record.get("diarization_status") in {"DONE", "DISABLED"}
            for record in records
            if record.get("status") == "DONE"
        ),
        "diarization_failed_batches": sum(
            record.get("diarization_status") == "FAILED" for record in records
        ),
        "stable_speakers": len(registry.speakers),
    }
    manifest = {
        "meeting_id": str(meeting_id),
        "promoted": True,
        "integrity": coverage,
        "metrics": metrics,
        "segments": len(segments),
        "full_file_rerun": False,
    }
    path = _batch_dir(meeting_id) / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("canonical_promoted meeting=%s metrics=%s", meeting_id, metrics)
    return manifest
