"""Xử lý một PCM window offline: STT + DIA + registry + silence segments."""

from __future__ import annotations

import json
import tempfile
import time
import unicodedata
import uuid
import wave
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Lock

import numpy as np
from scipy import signal
from sqlalchemy import delete

from src.db.enums import MeetingStatus
from src.db.models import Meeting, TranscriptSegment
from src.db.session import SessionLocal
from src.queue import get_redis
from src.services.diarize_stt import diarize_and_transcribe
from src.services.meeting_service import _now, _save_recording_as_mp3
from src.services.meeting_summary_service import enqueue_meeting_summary_after_end
from src.services.offline_meeting_stream_service import OFFLINE_ROOT
from src.services.offline_silence_segments import split_turns_on_silence
from src.services.offline_speaker_registry import MeetingSpeakerRegistry
from src.services.speaker_embedding import SpeakerEmbeddingExtractor
from src.services.stt_modal import diarize_and_transcribe_modal, transcribe_file_modal

SAMPLE_RATE = 16_000
SILENCE_SPLIT_S = 0.7
MIN_UTTERANCE_S = 1.5
MAX_UTTERANCE_S = 12.0
SILENCE_FLUSH_S = 0.7
SILENCE_RMS_THRESHOLD = 0.004
MAX_PARALLEL_WINDOWS = 3
INFERENCE_OVERLAP_S = 0.0
REGISTRY_THRESHOLD = 0.60
OFFLINE_DIARIZATION_THRESHOLD = 0.80
_extractor = SpeakerEmbeddingExtractor()
_window_pool = ThreadPoolExecutor(
    max_workers=MAX_PARALLEL_WINDOWS,
    thread_name_prefix="offline-stt",
)
_window_jobs: dict[uuid.UUID, list[Future[int]]] = {}
_window_jobs_lock = Lock()


def _remember_window_job(meeting_id: uuid.UUID, future: Future[int]) -> None:
    with _window_jobs_lock:
        active = [job for job in _window_jobs.get(meeting_id, []) if not job.done()]
        active.append(future)
        _window_jobs[meeting_id] = active


def _wait_window_jobs(meeting_id: uuid.UUID) -> None:
    with _window_jobs_lock:
        jobs = list(_window_jobs.pop(meeting_id, []))
    for job in jobs:
        job.result()


def _mark_sequence_processed(redis, state_key: str, sequence: int) -> None:
    redis.eval(
        """
        local current = tonumber(redis.call('HGET', KEYS[1], 'last_processed_sequence') or '-1')
        local incoming = tonumber(ARGV[1])
        if incoming > current then
            redis.call('HSET', KEYS[1], 'last_processed_sequence', incoming)
            redis.call('HSET', KEYS[1], 'last_stt_sequence', incoming)
        end
        """,
        1,
        state_key,
        sequence,
    )

_WHISPER_HALLUCINATIONS = (
    "cam on va hen gap lai",
    "cam on cac ban da theo doi",
    "hay dang ky kenh",
    "hen gap lai cac ban",
)


def _normalized_text(value: str) -> str:
    plain = unicodedata.normalize("NFD", value.casefold())
    return " ".join(
        "".join(ch for ch in plain if unicodedata.category(ch) != "Mn")
        .replace("đ", "d")
        .split()
    )


def _is_hallucination(value: str) -> bool:
    normalized = _normalized_text(value).strip(" .,!?:;-")
    return any(phrase in normalized for phrase in _WHISPER_HALLUCINATIONS)


def _live_rows(words, pcm16: np.ndarray, start_ms: int) -> list[dict]:
    """Create silence-delimited preview rows and reject words over silent audio."""
    usable = []
    for word in words:
        i0 = max(0, round(word.start * SAMPLE_RATE))
        i1 = min(pcm16.size, max(i0 + 1, round(word.end * SAMPLE_RATE)))
        clip = pcm16[i0:i1]
        rms = float(np.sqrt(np.mean(np.square(clip)))) if clip.size else 0.0
        if rms < 0.0025 or (word.confidence is not None and word.confidence < 0.25):
            continue
        usable.append(word)
    groups: list[list] = []
    for word in usable:
        if groups and word.start - groups[-1][-1].end <= SILENCE_SPLIT_S:
            groups[-1].append(word)
        else:
            groups.append([word])
    rows = []
    for group in groups:
        text = " ".join(word.text for word in group).strip()
        confidences = [
            float(word.confidence)
            for word in group
            if word.confidence is not None
        ]
        normalized = _normalized_text(text).strip(" .,!?:;-")
        if (
            not text
            or normalized in {"unk", "unknown"}
            or _is_hallucination(text)
            or (confidences and sum(confidences) / len(confidences) < 0.55)
            or (confidences and min(confidences) < 0.35)
        ):
            continue
        rows.append(
            {
                "start_ms": start_ms + round(group[0].start * 1000),
                "end_ms": start_ms + round(group[-1].end * 1000),
                "speaker_label": "Đang xác định người nói…",
                "text": text,
            }
        )
    return rows


def _redis_key(meeting_id: uuid.UUID, suffix: str) -> str:
    return f"offline-meeting:{meeting_id}:{suffix}"


def _wav_path(pcm: np.ndarray, sample_rate: int) -> Path:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        path = Path(tmp.name)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def _load_registry(meeting_id: uuid.UUID) -> MeetingSpeakerRegistry:
    raw = get_redis().get(_redis_key(meeting_id, "speakers"))
    if not raw:
        return MeetingSpeakerRegistry(REGISTRY_THRESHOLD)
    return MeetingSpeakerRegistry.from_dict(json.loads(raw), default_threshold=REGISTRY_THRESHOLD)


def _stable_speaker_map(
    registry: MeetingSpeakerRegistry,
    pcm16: np.ndarray,
    diarization,
    *,
    start_ms: int,
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    speakers = sorted({segment.speaker for segment in diarization})
    for local_speaker in speakers:
        clips = [
            pcm16[max(0, round(seg.start * SAMPLE_RATE)) : max(0, round(seg.end * SAMPLE_RATE))]
            for seg in diarization
            if seg.speaker == local_speaker
        ]
        clips = [clip for clip in clips if clip.size]
        if not clips:
            continue
        try:
            embedding = _extractor.trich_embedding(np.concatenate(clips), SAMPLE_RATE)
            mapping[local_speaker] = registry.match_or_create(embedding, seen_ms=start_ms)
        except (ValueError, RuntimeError):
            # Đoạn quá ngắn: giữ nhãn local tạm; final tail có thể reconcile lại.
            mapping[local_speaker] = local_speaker
    return mapping


def _field(fields: dict, name: str):
    return fields.get(name.encode()) if name.encode() in fields else fields.get(name)


def _merge_final_rows(rows: list[dict]) -> list[dict]:
    """Gộp cùng speaker qua biên inference window, vẫn giữ ranh giới im lặng thật."""
    merged: list[dict] = []
    silence_ms = round(SILENCE_SPLIT_S * 1000)
    for row in sorted(rows, key=lambda item: (item["start_ms"], item["end_ms"])):
        if (
            merged
            and merged[-1]["speaker_label"] == row["speaker_label"]
            and row["start_ms"] - merged[-1]["end_ms"] < silence_ms
        ):
            merged[-1]["end_ms"] = max(merged[-1]["end_ms"], row["end_ms"])
            merged[-1]["text"] = f'{merged[-1]["text"]} {row["text"]}'.strip()
        else:
            merged.append(dict(row))
    return merged


def process_pcm_message(meeting_id: uuid.UUID, fields: dict) -> int:
    """Xử lý một inference window đã buffer và giữ partial transcript trong Redis."""
    sequence = int(_field(fields, "sequence"))
    utterance_id = int(_field(fields, "utterance_id") or sequence)
    is_final = int(_field(fields, "is_final") or 0) == 1
    start_ms = int(_field(fields, "start_ms"))
    sample_rate = int(_field(fields, "sample_rate"))
    received_at_ms = int(_field(fields, "received_at_ms")) if (
        b"received_at_ms" in fields or "received_at_ms" in fields
    ) else 0
    total_started = time.perf_counter()
    queue_wait_ms = max(0, round(time.time() * 1000) - received_at_ms) if received_at_ms else 0
    pcm = np.frombuffer(_field(fields, "pcm"), dtype=np.float32).copy()
    if sample_rate != SAMPLE_RATE:
        pcm16 = signal.resample_poly(pcm, SAMPLE_RATE, sample_rate).astype(np.float32)
    else:
        pcm16 = pcm

    redis = get_redis()
    segments_key = _redis_key(meeting_id, "segments")

    # Live priority path: never wait for diarization/Curator before exposing text.
    path = _wav_path(pcm16, SAMPLE_RATE)
    try:
        modal_started = time.perf_counter()
        words, _text, _duration, metrics = transcribe_file_modal(
            path,
            skip_context_probe=True,
            beam_size=1,
        )
        modal_client_ms = round((time.perf_counter() - modal_started) * 1000)
    finally:
        path.unlink(missing_ok=True)

    rows = _live_rows(words, pcm16, start_ms)
    revision_key = _redis_key(meeting_id, "utterance-revisions")
    redis.eval(
            """
            local current = tonumber(redis.call('HGET', KEYS[2], ARGV[1]) or '-1')
            local incoming = tonumber(ARGV[2])
            if incoming < current then return 0 end
            redis.call('HSET', KEYS[1], ARGV[1], ARGV[3])
            redis.call('HSET', KEYS[2], ARGV[1], incoming)
            return 1
            """,
            2,
            segments_key,
            revision_key,
            str(utterance_id),
            sequence,
            json.dumps(rows, ensure_ascii=False),
    )
    redis.hset(
        _redis_key(meeting_id, "state"),
        mapping={
            "last_error": "",
            "metric_sequence": sequence,
            "metric_queue_wait_ms": queue_wait_ms,
            "metric_phowhisper_ms": round(float(metrics.get("t_gpu_s") or 0) * 1000),
            "metric_modal_client_ms": modal_client_ms,
            "metric_total_worker_ms": round((time.perf_counter() - total_started) * 1000),
            "live_mode": "vad-partial-final",
            "last_event": "final" if is_final else "partial",
        },
    )
    _mark_sequence_processed(redis, _redis_key(meeting_id, "state"), sequence)
    return len(rows)

    def _publish_stt_preview(partial: dict) -> None:
        """Expose STT immediately; the final speaker-labelled row replaces it later."""
        words = list(partial.get("words") or [])
        text = str(partial.get("text") or "").strip()
        if not text:
            return
        first_start = float(words[0].get("start", 0.0)) if words else 0.0
        last_end = float(words[-1].get("end", 0.0)) if words else float(
            partial.get("audio_duration_s") or 0.0
        )
        preview = [{
            "start_ms": start_ms + round(first_start * 1000),
            "end_ms": start_ms + round(last_end * 1000),
            "speaker_label": "Đang xác định người nói…",
            "text": text,
        }]
        redis.hset(
            segments_key,
            str(sequence),
            json.dumps(preview, ensure_ascii=False),
        )
        redis.hset(
            _redis_key(meeting_id, "state"),
            mapping={
                "last_stt_sequence": sequence,
                "metric_phowhisper_ms": round(float(partial.get("stt_s") or 0) * 1000),
                "stt_preview_ready_at_ms": round(time.time() * 1000),
                "last_error": "",
            },
        )

    path = _wav_path(pcm16, SAMPLE_RATE)
    try:
        # Modal GPU và diarization CPU độc lập, nên chạy đồng thời để giảm latency của mỗi window.
        modal_started = time.perf_counter()
        result = diarize_and_transcribe_modal(
            path,
            cluster_threshold=OFFLINE_DIARIZATION_THRESHOLD,
            fast_live=True,
            on_stt_ready=_publish_stt_preview,
        )
        modal_client_ms = round((time.perf_counter() - modal_started) * 1000)
        diarization = result.diarization
    finally:
        path.unlink(missing_ok=True)

    registry_started = time.perf_counter()
    registry = _load_registry(meeting_id)
    mapping = _stable_speaker_map(registry, pcm16, diarization, start_ms=start_ms)
    stable_turns = [
        replace(turn, speaker=mapping.get(turn.speaker, turn.speaker))
        for turn in result.turns
    ]
    segments = split_turns_on_silence(
        stable_turns,
        silence_split_s=SILENCE_SPLIT_S,
        speaker_labels=registry.labels(),
    )
    registry_ms = round((time.perf_counter() - registry_started) * 1000)
    redis.set(_redis_key(meeting_id, "speakers"), json.dumps(registry.to_dict()))
    # Window mới có overlap: bỏ các partial cũ chạm vùng overlap để không lặp text.
    for old_sequence, raw in redis.hgetall(segments_key).items():
        retained = [row for row in json.loads(raw) if int(row["end_ms"]) <= start_ms]
        redis.hset(segments_key, old_sequence, json.dumps(retained, ensure_ascii=False))
    redis.hset(
        segments_key,
        str(sequence),
        json.dumps(
            [
                {
                    "start_ms": start_ms + segment.start_ms,
                    "end_ms": start_ms + segment.end_ms,
                    "speaker_label": segment.speaker_label,
                    "text": segment.text,
                }
                for segment in segments
            ],
            ensure_ascii=False,
        ),
    )
    redis.hset(
        _redis_key(meeting_id, "state"),
        mapping={
            "last_processed_sequence": sequence,
            "last_stt_sequence": sequence,
            "last_dia_sequence": sequence,
            "last_error": "",
            "metric_sequence": sequence,
            "metric_queue_wait_ms": queue_wait_ms,
            "metric_phowhisper_ms": round(result.stt_s * 1000),
            "metric_diarization_ms": round(result.diarize_s * 1000),
            "metric_modal_wall_ms": round(result.wall_s * 1000),
            "metric_modal_client_ms": modal_client_ms,
            "metric_speaker_registry_ms": registry_ms,
            "metric_total_worker_ms": round((time.perf_counter() - total_started) * 1000),
        },
    )
    return len(segments)


def buffer_pcm_message(meeting_id: uuid.UUID, fields: dict, *, force: bool = False) -> int:
    """VAD over 1s transport chunks; grow one utterance and schedule partial/final STT."""
    redis = get_redis()
    sequence = int(_field(fields, "sequence"))
    raw_pcm = _field(fields, "pcm")
    pcm = np.frombuffer(raw_pcm, dtype=np.float32)
    rms = float(np.sqrt(np.mean(np.square(pcm)))) if pcm.size else 0.0
    meta = {
        "sequence": sequence,
        "start_ms": int(_field(fields, "start_ms")),
        "end_ms": int(_field(fields, "end_ms")),
        "sample_rate": int(_field(fields, "sample_rate")),
        "received_at_ms": int(_field(fields, "received_at_ms")) if (
            b"received_at_ms" in fields or "received_at_ms" in fields
        ) else 0,
        "speech": rms >= SILENCE_RMS_THRESHOLD,
        "rms": round(rms, 6),
    }
    redis.hset(_redis_key(meeting_id, "pcm-buffer"), str(sequence), raw_pcm)
    redis.hset(_redis_key(meeting_id, "pcm-meta"), str(sequence), json.dumps(meta))
    return flush_buffered_pcm(meeting_id, force=force)


def flush_buffered_pcm(meeting_id: uuid.UUID, *, force: bool) -> int:
    redis = get_redis()
    raw_meta = redis.hgetall(_redis_key(meeting_id, "pcm-meta"))
    if not raw_meta:
        return 0
    metas = sorted((json.loads(value) for value in raw_meta.values()), key=lambda item: item["sequence"])
    duration_s = sum((item["end_ms"] - item["start_ms"]) / 1000 for item in metas)
    has_speech = any(bool(item.get("speech")) for item in metas)
    trailing_silence_s = 0.0
    for item in reversed(metas):
        if item.get("speech"):
            break
        trailing_silence_s += (item["end_ms"] - item["start_ms"]) / 1000
    state_key = _redis_key(meeting_id, "state")
    last_partial = int(redis.hget(state_key, "last_partial_sequence") or -1)
    final_due = force or (
        has_speech
        and duration_s >= MIN_UTTERANCE_S
        and (trailing_silence_s >= SILENCE_FLUSH_S or duration_s >= MAX_UTTERANCE_S)
    )
    partial_due = (
        has_speech
        and duration_s >= MIN_UTTERANCE_S
        and metas[-1]["sequence"] - last_partial >= 2
        and not final_due
    )
    if not has_speech and (force or duration_s >= 2.0):
        redis.delete(_redis_key(meeting_id, "pcm-buffer"), _redis_key(meeting_id, "pcm-meta"))
        _mark_sequence_processed(redis, state_key, metas[-1]["sequence"])
        return 0
    if not partial_due and not final_due:
        return 0
    parts: list[np.ndarray] = []
    for item in metas:
        raw = redis.hget(_redis_key(meeting_id, "pcm-buffer"), str(item["sequence"]))
        pcm = np.frombuffer(raw, dtype=np.float32)
        if item["sample_rate"] != SAMPLE_RATE:
            pcm = signal.resample_poly(pcm, SAMPLE_RATE, item["sample_rate"]).astype(np.float32)
        parts.append(pcm)
    fresh_pcm = np.concatenate(parts) if parts else np.empty(0, dtype=np.float32)
    window_start_ms = metas[0]["start_ms"]
    fields = {
        "sequence": str(metas[-1]["sequence"]),
        "utterance_id": str(metas[0]["sequence"]),
        "is_final": "1" if final_due else "0",
        "start_ms": str(window_start_ms),
        "end_ms": str(metas[-1]["end_ms"]),
        "sample_rate": str(SAMPLE_RATE),
        "received_at_ms": str(metas[-1].get("received_at_ms") or 0),
        "pcm": fresh_pcm.tobytes(),
    }
    future = _window_pool.submit(process_pcm_message, meeting_id, fields)
    _remember_window_job(meeting_id, future)
    redis.hset(state_key, "last_partial_sequence", metas[-1]["sequence"])
    if final_due:
        redis.delete(_redis_key(meeting_id, "pcm-buffer"), _redis_key(meeting_id, "pcm-meta"))
    return 1


def finalize_meeting(meeting_id: uuid.UUID, final_sequence: int) -> None:
    """End barrier: persist final DB rows only after all sequences are processed."""
    redis = get_redis()
    state_key = _redis_key(meeting_id, "state")
    _wait_window_jobs(meeting_id)
    _mark_sequence_processed(redis, state_key, final_sequence)
    if redis.hget(state_key, "transcript_ready") == b"1":
        return
    finalize_lock = _redis_key(meeting_id, "finalize-lock")
    if not redis.set(finalize_lock, "1", nx=True, ex=300):
        return
    processed = int(redis.hget(state_key, "last_processed_sequence") or -1)
    if processed < final_sequence:
        raise RuntimeError(f"Offline tail chưa xong: processed={processed}, final={final_sequence}")
    rows: list[dict] = []
    for sequence, raw in redis.hgetall(_redis_key(meeting_id, "segments")).items():
        _ = sequence
        rows.extend(json.loads(raw))
    unique_rows: list[dict] = []
    seen_rows: set[tuple[int, int, str]] = set()
    for row in rows:
        signature = (
            int(row["start_ms"]),
            int(row["end_ms"]),
            " ".join(str(row["text"]).casefold().split()),
        )
        if signature in seen_rows:
            continue
        seen_rows.add(signature)
        unique_rows.append(row)
    rows = unique_rows
    rows = _merge_final_rows(rows)

    folder = OFFLINE_ROOT / str(meeting_id)
    archive = b"".join(path.read_bytes() for path in sorted(folder.glob("*.webm")))
    summary_args: dict | None = None
    with SessionLocal() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            return
        db.execute(delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id))
        for index, row in enumerate(rows):
            db.add(
                TranscriptSegment(
                    meeting_id=meeting_id,
                    job_id=None,
                    chunk_index=index,
                    start_ms=row["start_ms"],
                    end_ms=row["end_ms"],
                    text_raw=row["text"],
                    speaker_label=row["speaker_label"],
                )
            )
        if archive:
            meeting.recording_object_key = _save_recording_as_mp3(meeting_id, archive)
        meeting.status = MeetingStatus.ENDED
        meeting.ended_at = meeting.ended_at or _now()
        meeting.progress_stage = "Transcript offline đã sẵn sàng"
        meeting.progress_pct = 100
        summary_args = {
            "user_id": meeting.host_id,
            "meeting_id": meeting.id,
            "title": meeting.title,
            "segment_count": len(rows),
            "start_ms": rows[0]["start_ms"] if rows else 0,
            "end_ms": rows[-1]["end_ms"] if rows else 0,
        }
        db.commit()
    if summary_args is not None and rows:
        job_id = enqueue_meeting_summary_after_end(**summary_args)
        redis.hset(state_key, "summary_job_id", job_id or "already-queued")
    redis.hset(state_key, mapping={"transcript_ready": "1"})


def recover_offline_meeting(meeting_id: uuid.UUID) -> None:
    """RQ fallback duy nhất khi streaming hỏng: chạy lại từ durable recording."""
    folder = OFFLINE_ROOT / str(meeting_id)
    archive = b"".join(path.read_bytes() for path in sorted(folder.glob("*.webm")))
    if not archive:
        raise RuntimeError("Không có durable recording để recovery")
    recording_key = _save_recording_as_mp3(meeting_id, archive)
    result = diarize_and_transcribe(
        recording_key,
        cluster_threshold=OFFLINE_DIARIZATION_THRESHOLD,
    )
    speaker_ids = {turn.speaker for turn in result.turns}
    labels = {
        speaker: f"Người nói {index + 1}"
        for index, speaker in enumerate(sorted(speaker_ids))
    }
    rows = split_turns_on_silence(
        result.turns,
        silence_split_s=SILENCE_SPLIT_S,
        speaker_labels=labels,
    )
    summary_args: dict | None = None
    with SessionLocal() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            return
        db.execute(delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id))
        for index, row in enumerate(rows):
            db.add(
                TranscriptSegment(
                    meeting_id=meeting_id,
                    job_id=None,
                    chunk_index=index,
                    start_ms=row.start_ms,
                    end_ms=row.end_ms,
                    text_raw=row.text,
                    speaker_label=row.speaker_label,
                )
            )
        meeting.recording_object_key = recording_key
        meeting.status = MeetingStatus.ENDED
        meeting.ended_at = meeting.ended_at or _now()
        meeting.progress_stage = "Transcript offline đã recovery từ recording"
        meeting.progress_pct = 100
        summary_args = {
            "user_id": meeting.host_id,
            "meeting_id": meeting.id,
            "title": meeting.title,
            "segment_count": len(rows),
            "start_ms": rows[0].start_ms if rows else 0,
            "end_ms": rows[-1].end_ms if rows else 0,
        }
        db.commit()
    redis = get_redis()
    if summary_args is not None and rows:
        job_id = enqueue_meeting_summary_after_end(**summary_args)
        redis.hset(
            _redis_key(meeting_id, "state"),
            "summary_job_id",
            job_id or "already-queued",
        )
    redis.hset(
        _redis_key(meeting_id, "state"),
        mapping={"transcript_ready": "1", "recovered_from_recording": "1", "last_error": ""},
    )
