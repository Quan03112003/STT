"""Relabel the fixed Curator workshop export with Gemini audio understanding.

This is an offline dataset tool. It only SELECTs AudioJob metadata, downloads the
original object, clips temporary audio, and writes a separate local dataset.

Safe planning run (no audio download and no Gemini call):

    python scripts/relabel_workshops_gemini.py --dry-run

Smoke test two batches, then resume later:

    python scripts/relabel_workshops_gemini.py --job-id <uuid> --max-batches 2
    python scripts/relabel_workshops_gemini.py --resume
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.agents.formatting import parse_transcript, to_meeting_format  # noqa: E402
from src.db.models.audio import AudioJob  # noqa: E402
from src.db.session import SessionLocal  # noqa: E402
from src.services.storage_service import get_storage_service  # noqa: E402

LOGGER = logging.getLogger("curator-gemini")
JOB_IDS = (
    "317c3675-8a87-42be-8b9c-513f9ad3530a",
    "c61766f6-4b23-4784-a8c8-5b0881cfcbe1",
    "1bff1edc-2d31-4ebc-a2df-e340ffea660c",
    "178b2e81-53f0-496c-b3ea-ec189c09bd4b",
    "bc9632d8-d0c8-4c03-9404-bfba43b45994",
    "536cee95-011f-4fae-8310-09276c987e25",
    "c406c935-1be8-424d-b091-dd884378a264",
    "97ab3777-560c-47bc-a7ae-de4e819dcfbd",
    "b374f2d2-b1cc-4662-9c13-193ed43a6f66",
    "3734e973-9f1c-4b52-a3a6-0c7f0a80828d",
)
EXPORT_DIR = REPO_ROOT / "curator_finetune" / "data" / "workshop_export"
OUTPUT_DIR = REPO_ROOT / "curator_finetune" / "data" / "workshop_gemini"
GLOSSARY_PATH = REPO_ROOT / "data" / "glossary.txt"
TECH_TERMS_PATH = REPO_ROOT / "data" / "tech_terms.txt"
MAX_SEGMENTS_PER_BATCH = 8
MAX_BATCH_AUDIO_MS = 180_000
MAX_CONCURRENCY = 2
DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_OPENROUTER_MODEL = "google/gemini-2.5-pro"
DEFAULT_DEEPGRAM_MODEL = "nova-3"
DEEPGRAM_LOW_CONFIDENCE = 0.75
SOURCE_KEYS = (
    "segment_db_id",
    "segment_id",
    "start_ms",
    "end_ms",
    "speaker_label",
    "speaker_user_id",
    "confidence",
    "needs_review",
    "text_raw",
    "deepseek_cleaned",
)
CANONICAL_PROMPT = """You are a Vietnamese ASR transcript correction specialist.

You are given:
1. the ORIGINAL AUDIO;
2. PhoWhisper raw transcript;
3. an earlier DeepSeek correction;
4. neighboring segments for context;
5. a project glossary and technical-term vocabulary.

The AUDIO is the highest source of truth.

TASK:
For every segment, produce the most faithful transcript of what was actually spoken.

Correct ASR errors, Vietnamese words, English technical terms pronounced in Vietnamese,
abbreviations, product/model/framework names, punctuation, capitalization, and obvious
number/date/time formatting only when supported by the audio.

STRICT RULES:
- Do not summarize, paraphrase, improve ideas, remove awkward repetitions, or add information.
- Do not merge or split segments. Preserve segment IDs and order exactly.
- Return exactly one output item for every input segment.
- Preserve dialect and natural spoken language.
- DeepSeek is only a hint. If it conflicts with audio, follow audio.
- If a technical or proper-name correction is uncertain, do not invent a plausible name.
- Return structured JSON only: {"segments":[{"id":"S1","text":"...","uncertain":false,
  "uncertain_spans":[]}]}
"""
LABEL_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "text": {"type": "string"},
                    "uncertain": {"type": "boolean"},
                    "uncertain_spans": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "text", "uncertain", "uncertain_spans"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["segments"],
    "additionalProperties": False,
}


def _redact_secrets(value: object) -> str:
    """Remove API credentials from SDK exceptions before logging or persistence."""
    scrubbed = str(value)
    scrubbed = re.sub(r"(?i)([?&]key=)[^&\s\"'<>]+", r"\1<redacted>", scrubbed)
    scrubbed = re.sub(
        r"\b(?:AIza[A-Za-z0-9_-]{20,}|AQ\.[A-Za-z0-9_-]{20,}|sk-or-v1-[A-Za-z0-9_-]{20,})\b",
        "<redacted>",
        scrubbed,
    )
    return scrubbed


@dataclass(frozen=True, slots=True)
class Batch:
    job_id: str
    block_id: str
    index: int
    segments: tuple[dict[str, Any], ...]

    @property
    def start_ms(self) -> int:
        return int(self.segments[0]["start_ms"])

    @property
    def end_ms(self) -> int:
        return int(self.segments[-1]["end_ms"])

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def ids(self) -> list[str]:
        return [str(segment["segment_id"]) for segment in self.segments]


class NonRetryableProviderError(RuntimeError):
    """Authentication, billing, or request errors that backoff cannot fix."""


def _enable_database_read_only(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET TRANSACTION READ ONLY"))


def _load_sources(job_ids: list[str]) -> dict[str, dict[str, Any]]:
    sources: dict[str, dict[str, Any]] = {}
    for job_id in job_ids:
        path = EXPORT_DIR / f"{job_id}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Missing workshop export: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("audio_job_id") != job_id:
            raise ValueError(f"Wrong audio_job_id in {path}")
        segments = payload.get("segments")
        if not isinstance(segments, list) or payload.get("segment_count") != len(segments):
            raise ValueError(f"Invalid segment_count in {path}")
        expected = [f"S{i}" for i in range(1, len(segments) + 1)]
        if [segment.get("segment_id") for segment in segments] != expected:
            raise ValueError(f"Non-continuous segment IDs in {path}")
        if any(segment.get("text_raw") is None for segment in segments):
            raise ValueError(f"A segment has null text_raw in {path}")
        sources[job_id] = payload
    return sources


def _resolve_audio_jobs(job_ids: list[str]) -> dict[str, str]:
    uuids = [UUID(job_id) for job_id in job_ids]
    with SessionLocal() as db:
        try:
            _enable_database_read_only(db)
            jobs = db.scalars(select(AudioJob).where(AudioJob.id.in_(uuids))).all()
            result = {str(job.id): job.source_object_key for job in jobs}
        finally:
            db.rollback()
    missing = [job_id for job_id in job_ids if not result.get(job_id)]
    if missing:
        raise ValueError(f"AudioJob/source_object_key missing: {', '.join(missing)}")
    return result


def _blocks_for_source(source: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    segments_by_id = {segment["segment_id"]: segment for segment in source["segments"]}
    items = [
        {
            "id": segment["segment_id"],
            "text": segment["text_raw"],
            "start": segment["start_ms"] / 1000,
            "duration": (segment["end_ms"] - segment["start_ms"]) / 1000,
            "speaker_label": segment.get("speaker_label"),
            "speaker_user_id": segment.get("speaker_user_id"),
            "confidence": segment.get("confidence"),
        }
        for segment in source["segments"]
    ]
    total_duration = max((segment["end_ms"] for segment in source["segments"]), default=0) / 1000
    formatted = to_meeting_format(
        items,
        title=source.get("title", ""),
        job_id=source["audio_job_id"],
        total_duration_sec=total_duration,
    )
    transcript = parse_transcript(formatted, default_title=source.get("title", ""))
    return [
        (block.id, [segments_by_id[segment.id] for segment in block.segments])
        for block in transcript.blocks
    ]


def _successful_ids(existing: dict[str, Any] | None, source: dict[str, Any]) -> set[str]:
    if not existing:
        return set()
    existing_by_id = {segment.get("segment_id"): segment for segment in existing.get("segments", [])}
    successful: set[str] = set()
    for source_segment in source["segments"]:
        prior = existing_by_id.get(source_segment["segment_id"])
        if not prior:
            continue
        for key in SOURCE_KEYS:
            if prior.get(key) != source_segment.get(key):
                raise ValueError(
                    f"Resume source mismatch for {source['audio_job_id']} {source_segment['segment_id']} ({key})"
                )
        if prior.get("gemini_status") == "success" and isinstance(prior.get("gemini_cleaned"), str):
            successful.add(source_segment["segment_id"])
    return successful


def _build_batches(
    source: dict[str, Any], *, skip_ids: set[str] | None = None
) -> list[Batch]:
    skip_ids = skip_ids or set()
    batches: list[Batch] = []
    for block_id, block_segments in _blocks_for_source(source):
        current: list[dict[str, Any]] = []
        for segment in block_segments:
            if segment["segment_id"] in skip_ids:
                if current:
                    batches.append(Batch(source["audio_job_id"], block_id, len(batches) + 1, tuple(current)))
                    current = []
                continue
            proposed_duration = int(segment["end_ms"]) - int(current[0]["start_ms"]) if current else 0
            if current and (
                len(current) >= MAX_SEGMENTS_PER_BATCH or proposed_duration > MAX_BATCH_AUDIO_MS
            ):
                batches.append(Batch(source["audio_job_id"], block_id, len(batches) + 1, tuple(current)))
                current = []
            current.append(segment)
        if current:
            batches.append(Batch(source["audio_job_id"], block_id, len(batches) + 1, tuple(current)))
    return batches


def _ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError("imageio-ffmpeg is required to clip workshop audio") from exc


def _download_original(object_key: str, directory: Path) -> Path:
    audio = get_storage_service().download_file(object_key)
    suffix = Path(object_key).suffix or ".mp3"
    path = directory / f"original{suffix}"
    path.write_bytes(audio)
    return path


def _clip_audio(original: Path, batch: Batch, directory: Path) -> Path:
    output = directory / f"batch-{batch.index:04d}.mp3"
    result = subprocess.run(
        [
            _ffmpeg_executable(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(original),
            "-ss",
            f"{batch.start_ms / 1000:.3f}",
            "-t",
            f"{batch.duration_ms / 1000:.3f}",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "4",
            str(output),
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0 or not output.is_file() or output.stat().st_size < 64:
        error = (result.stderr or b"").decode("utf-8", errors="ignore")[-500:]
        raise RuntimeError(f"FFmpeg clip failed for batch {batch.index}: {error}")
    return output


def _label_prompt(batch: Batch, glossary: str, tech_terms: str) -> str:
    lines = [
        CANONICAL_PROMPT,
        f"AUDIO CLIP START IN ORIGINAL AUDIO: {batch.start_ms} ms",
        f"PRODUCTION BLOCK: {batch.block_id}",
        "SEGMENTS:",
    ]
    for segment in batch.segments:
        relative_start = int(segment["start_ms"]) - batch.start_ms
        relative_end = int(segment["end_ms"]) - batch.start_ms
        lines.extend(
            [
                f"[{segment['segment_id']}]",
                f"original_start_ms: {segment['start_ms']}",
                f"original_end_ms: {segment['end_ms']}",
                f"relative_start_ms: {relative_start}",
                f"relative_end_ms: {relative_end}",
                f"PhoWhisper: {json.dumps(segment['text_raw'], ensure_ascii=False)}",
                f"DeepSeek: {json.dumps(segment.get('deepseek_cleaned'), ensure_ascii=False)}",
                "",
            ]
        )
    lines.extend(["PROJECT GLOSSARY:", glossary, "TECHNICAL TERMS:", tech_terms])
    return "\n".join(lines)


def _parse_response(raw: str, expected_ids: list[str]) -> dict[str, dict[str, Any]]:
    candidate = raw.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
    payload = json.loads(candidate)
    items = payload.get("segments") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("Gemini response has no segments array")
    ids = [item.get("id") for item in items if isinstance(item, dict)]
    if ids != expected_ids or len(items) != len(expected_ids):
        raise ValueError(f"Gemini IDs mismatch: expected {expected_ids}, got {ids}")
    result: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item.get("text"), str) or not item["text"].strip():
            raise ValueError(f"Gemini returned empty text for {item.get('id')}")
        spans = item.get("uncertain_spans", [])
        if not isinstance(spans, list) or not all(isinstance(value, str) for value in spans):
            raise ValueError(f"Invalid uncertain_spans for {item['id']}")
        result[item["id"]] = {
            "text": item["text"],
            "uncertain": bool(item.get("uncertain", False)),
            "uncertain_spans": spans,
        }
    return result


def _gemini_once(model_name: str, api_key: str, clip: Path, prompt: str, timeout: int) -> str:
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=timeout * 1000),
    )
    try:
        response = client.models.generate_content(
            model=model_name,
            contents=[
                prompt,
                types.Part.from_bytes(
                    data=clip.read_bytes(),
                    mime_type=mimetypes.guess_type(clip.name)[0] or "audio/mpeg",
                ),
            ],
            config=types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json",
                response_json_schema=LABEL_RESPONSE_SCHEMA,
            ),
        )
        return response.text
    finally:
        client.close()


def _openrouter_once(model_name: str, api_key: str, clip: Path, prompt: str, timeout: int) -> str:
    import httpx

    audio_base64 = base64.b64encode(clip.read_bytes()).decode("ascii")
    response = httpx.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/AI20K-Build-Phase-Cohort-3/P-034",
            "X-Title": "P-034 Curator Workshop Relabel",
        },
        json={
            "model": model_name,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "input_audio",
                            "input_audio": {"data": audio_base64, "format": "mp3"},
                        },
                    ],
                }
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
    )
    if response.is_error:
        detail = _redact_secrets(response.text[:1000])
        error_type = (
            NonRetryableProviderError
            if 400 <= response.status_code < 500 and response.status_code != 429
            else RuntimeError
        )
        raise error_type(f"OpenRouter HTTP {response.status_code}: {detail}")
    payload = response.json()
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("OpenRouter response has no message content") from exc
    if not isinstance(content, str):
        raise ValueError("OpenRouter message content is not text")
    return content


def _segment_for_word(batch: Batch, start_seconds: float, end_seconds: float) -> dict[str, Any]:
    """Map one Deepgram word to the source segment with the strongest overlap."""
    start_ms = start_seconds * 1000
    end_ms = end_seconds * 1000
    midpoint_ms = (start_ms + end_ms) / 2
    scored: list[tuple[float, float, dict[str, Any]]] = []
    for segment in batch.segments:
        relative_start = int(segment["start_ms"]) - batch.start_ms
        relative_end = int(segment["end_ms"]) - batch.start_ms
        overlap = max(0.0, min(end_ms, relative_end) - max(start_ms, relative_start))
        distance = abs(midpoint_ms - ((relative_start + relative_end) / 2))
        scored.append((overlap, -distance, segment))
    return max(scored, key=lambda item: (item[0], item[1]))[2]


def _deepgram_labels(batch: Batch, payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Convert Deepgram word timings to the fixed one-label-per-source-segment schema."""
    try:
        alternative = payload["results"]["channels"][0]["alternatives"][0]
        words = alternative["words"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Deepgram response has no channel/alternative/words") from exc
    if not isinstance(words, list):
        raise ValueError("Deepgram words is not an array")

    assigned: dict[str, list[dict[str, Any]]] = {segment_id: [] for segment_id in batch.ids}
    for word in words:
        if not isinstance(word, dict) or not isinstance(word.get("word"), str):
            continue
        try:
            segment = _segment_for_word(batch, float(word["start"]), float(word["end"]))
        except (KeyError, TypeError, ValueError):
            continue
        assigned[str(segment["segment_id"])].append(word)

    labels: dict[str, dict[str, Any]] = {}
    source_by_id = {str(segment["segment_id"]): segment for segment in batch.segments}
    for segment_id in batch.ids:
        segment_words = assigned[segment_id]
        if not segment_words:
            labels[segment_id] = {
                "text": str(source_by_id[segment_id]["text_raw"]),
                "uncertain": True,
                "uncertain_spans": ["Deepgram returned no words for this timestamp; retained text_raw"],
                "provider": "deepgram",
                "confidence": None,
                "alignment_word_count": 0,
            }
            continue
        text_value = " ".join(
            str(word.get("punctuated_word") or word["word"]).strip()
            for word in segment_words
            if str(word.get("punctuated_word") or word["word"]).strip()
        ).strip()
        if not text_value:
            raise ValueError(f"Deepgram returned empty aligned text for {segment_id}")
        confidences = [
            float(word["confidence"])
            for word in segment_words
            if isinstance(word.get("confidence"), int | float)
        ]
        confidence = sum(confidences) / len(confidences) if confidences else None
        low_confidence = confidence is None or confidence < DEEPGRAM_LOW_CONFIDENCE
        labels[segment_id] = {
            "text": text_value,
            "uncertain": low_confidence,
            "uncertain_spans": ["Deepgram low-confidence aligned words"] if low_confidence else [],
            "provider": "deepgram",
            "confidence": round(confidence, 4) if confidence is not None else None,
            "alignment_word_count": len(segment_words),
        }
    return labels


def _deepgram_once(
    model_name: str, api_key: str, clip: Path, batch: Batch, timeout: int
) -> dict[str, dict[str, Any]]:
    import httpx

    response = httpx.post(
        "https://api.deepgram.com/v1/listen",
        headers={
            "Authorization": f"Token {api_key}",
            "Content-Type": mimetypes.guess_type(clip.name)[0] or "audio/mpeg",
        },
        params={
            "model": model_name,
            "language": "vi",
            "smart_format": "true",
            "punctuate": "true",
            "utterances": "true",
        },
        content=clip.read_bytes(),
        timeout=timeout,
    )
    if response.is_error:
        detail = _redact_secrets(response.text[:1000])
        error_type = (
            NonRetryableProviderError
            if 400 <= response.status_code < 500 and response.status_code != 429
            else RuntimeError
        )
        raise error_type(f"Deepgram HTTP {response.status_code}: {detail}")
    labels = _deepgram_labels(batch, response.json())
    for label in labels.values():
        label["model"] = model_name
    return labels


def _deepgram_with_backoff(
    model_name: str, api_key: str, clip: Path, batch: Batch, timeout: int
) -> dict[str, dict[str, Any]]:
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            return _deepgram_once(model_name, api_key, clip, batch, timeout)
        except NonRetryableProviderError as exc:
            raise RuntimeError(f"deepgram request rejected: {_redact_secrets(exc)}") from exc
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                delay = 2 ** (attempt - 1)
                LOGGER.warning(
                    "deepgram API attempt %d failed (%s); retrying in %ds",
                    attempt,
                    type(exc).__name__,
                    delay,
                )
                time.sleep(delay)
    raise RuntimeError(
        "deepgram API failed after 3 attempts: "
        f"{type(last_error).__name__}: {_redact_secrets(last_error)}"
    )


def _call_with_backoff(
    provider: str,
    model_name: str,
    api_key: str,
    clip: Path,
    prompt: str,
    timeout: int,
) -> str:
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            if provider == "openrouter":
                return _openrouter_once(model_name, api_key, clip, prompt, timeout)
            return _gemini_once(model_name, api_key, clip, prompt, timeout)
        except NonRetryableProviderError as exc:
            raise RuntimeError(f"{provider} request rejected: {_redact_secrets(exc)}") from exc
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                delay = 2 ** (attempt - 1)
                LOGGER.warning(
                    "%s API attempt %d failed (%s); retrying in %ds",
                    provider,
                    attempt,
                    type(exc).__name__,
                    delay,
                )
                time.sleep(delay)
    raise RuntimeError(
        f"{provider} API failed after 3 attempts: {type(last_error).__name__}: "
        f"{_redact_secrets(last_error)}"
    )


def _label_batch(
    batch: Batch,
    clip: Path,
    *,
    provider: str,
    model_name: str,
    api_key: str,
    glossary: str,
    tech_terms: str,
    timeout: int,
) -> dict[str, dict[str, Any]]:
    if provider == "deepgram":
        return _deepgram_with_backoff(model_name, api_key, clip, batch, timeout)
    prompt = _label_prompt(batch, glossary, tech_terms)
    last_error: Exception | None = None
    for validation_attempt in range(1, 3):
        try:
            raw = _call_with_backoff(provider, model_name, api_key, clip, prompt, timeout)
            labels = _parse_response(raw, batch.ids)
            for label in labels.values():
                label["provider"] = provider
                label["model"] = model_name
            return labels
        except (json.JSONDecodeError, ValueError) as exc:
            last_error = exc
            if validation_attempt < 2:
                LOGGER.warning("Batch %s malformed (%s); retrying once", batch.index, type(exc).__name__)
    raise RuntimeError(f"Invalid Gemini response after one retry: {last_error}")


def _normalized(value: str | None) -> str:
    if not value:
        return ""
    without_punctuation = "".join(
        "" if unicodedata.category(char)[0] in {"P", "S"} else char.casefold()
        for char in value
    )
    return " ".join(without_punctuation.split())


def _latin_terms(value: str | None) -> set[str]:
    return {term.casefold() for term in re.findall(r"\b[A-Za-z][A-Za-z0-9.+#/_-]*\b", value or "")}


def _numbers(value: str | None) -> set[str]:
    return set(re.findall(r"\b\d+(?:[.,:/-]\d+)*\b", value or ""))


def _comparison(source: dict[str, Any], gemini: dict[str, Any] | None) -> dict[str, Any]:
    raw = source["text_raw"]
    deepseek = source.get("deepseek_cleaned")
    if gemini is None:
        return {
            "deepseek_gemini_same": False,
            "text_similarity": None,
            "gemini_changed_from_raw": None,
            "deepseek_changed_from_raw": bool(deepseek and _normalized(deepseek) != _normalized(raw)),
            "review_flags": ["gemini_failed"],
        }
    cleaned = gemini["text"]
    norm_gemini = _normalized(cleaned)
    norm_deepseek = _normalized(deepseek)
    norm_raw = _normalized(raw)
    similarity = SequenceMatcher(None, norm_deepseek, norm_gemini).ratio() if deepseek else 0.0
    flags: list[str] = []
    if not deepseek:
        flags.append("deepseek_missing")
    elif norm_deepseek != norm_gemini and similarity < 0.9:
        flags.append("deepseek_gemini_disagree")
    if _latin_terms(cleaned) != _latin_terms(deepseek):
        flags.append("technical_term_changed")
    if _numbers(cleaned) != _numbers(deepseek):
        flags.append("number_changed")
    if gemini["uncertain"]:
        flags.append("gemini_uncertain")
    if similarity < 0.65:
        flags.append("large_edit")
    return {
        "deepseek_gemini_same": bool(deepseek) and norm_deepseek == norm_gemini,
        "text_similarity": round(similarity, 4),
        "gemini_changed_from_raw": norm_gemini != norm_raw,
        "deepseek_changed_from_raw": bool(deepseek) and norm_deepseek != norm_raw,
        "review_flags": flags,
    }


def _initial_output(source: dict[str, Any], existing: dict[str, Any] | None, force: bool) -> dict[str, Any]:
    existing_by_id = {
        segment.get("segment_id"): segment for segment in (existing or {}).get("segments", [])
    }
    output_segments: list[dict[str, Any]] = []
    for source_segment in source["segments"]:
        prior = existing_by_id.get(source_segment["segment_id"])
        if prior and not force and prior.get("gemini_status") == "success":
            output_segments.append(prior)
            continue
        output_segments.append(
            {
                **source_segment,
                "gemini_cleaned": None,
                "gemini_uncertain": False,
                "gemini_uncertain_spans": [],
                "gemini_status": "pending",
                "deepseek_gemini_same": False,
                "text_similarity": None,
                "gemini_changed_from_raw": None,
                "deepseek_changed_from_raw": bool(
                    source_segment.get("deepseek_cleaned")
                    and _normalized(source_segment["deepseek_cleaned"]) != _normalized(source_segment["text_raw"])
                ),
                "review_flags": [],
            }
        )
    return {
        "audio_job_id": source["audio_job_id"],
        "title": source.get("title", ""),
        "segment_count": len(output_segments),
        "segments": output_segments,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _apply_batch_result(output: dict[str, Any], batch: Batch, result: dict[str, dict[str, Any]] | Exception) -> None:
    by_id = {segment["segment_id"]: segment for segment in output["segments"]}
    for source in batch.segments:
        target = by_id[source["segment_id"]]
        if isinstance(result, Exception):
            target.update(
                {
                    "gemini_cleaned": None,
                    "gemini_status": "failed",
                    "gemini_error": (
                        f"batch {batch.index}: {type(result).__name__}: {_redact_secrets(result)}"
                    )[:500],
                    **_comparison(source, None),
                }
            )
            continue
        label = result[source["segment_id"]]
        target.pop("gemini_error", None)
        target.update(
            {
                "gemini_cleaned": label["text"],
                "gemini_uncertain": label["uncertain"],
                "gemini_uncertain_spans": label["uncertain_spans"],
                "gemini_status": "success",
                "label_provider": label.get("provider", "gemini"),
                "label_model": label.get("model"),
                "label_confidence": label.get("confidence"),
                "alignment_word_count": label.get("alignment_word_count"),
                **_comparison(source, label),
            }
        )
        if label.get("provider") == "deepgram":
            if label.get("alignment_word_count") == 0:
                target["review_flags"].append("deepgram_no_words_aligned")
            elif label.get("uncertain"):
                target["review_flags"].append("deepgram_low_confidence")


def _validate_source_preserved(source: dict[str, Any], output: dict[str, Any]) -> None:
    output_by_id = {segment["segment_id"]: segment for segment in output["segments"]}
    for original in source["segments"]:
        relabeled = output_by_id.get(original["segment_id"])
        if relabeled is None:
            raise ValueError(f"Output lost {source['audio_job_id']} {original['segment_id']}")
        for key in SOURCE_KEYS:
            if relabeled.get(key) != original.get(key):
                raise ValueError(f"Output changed source field {key} for {original['segment_id']}")


def _write_review_and_manifest(
    job_ids: list[str], provider: str, model_name: str, batches_total: int
) -> dict[str, Any]:
    all_segments: list[tuple[str, dict[str, Any]]] = []
    per_job: list[dict[str, Any]] = []
    for job_id in job_ids:
        path = OUTPUT_DIR / f"{job_id}.json"
        if not path.is_file():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        segments = payload["segments"]
        all_segments.extend((job_id, segment) for segment in segments)
        per_job.append(
            {
                "audio_job_id": job_id,
                "total_segments": len(segments),
                "gemini_success": sum(s.get("gemini_status") == "success" for s in segments),
                "gemini_failed": sum(s.get("gemini_status") == "failed" for s in segments),
                "gemini_pending": sum(s.get("gemini_status") == "pending" for s in segments),
            }
        )
    review_rows = []
    for job_id, segment in all_segments:
        if not segment.get("review_flags"):
            continue
        review_rows.append(
            {
                "audio_job_id": job_id,
                "segment_id": segment["segment_id"],
                "start_ms": segment["start_ms"],
                "end_ms": segment["end_ms"],
                "text_raw": segment["text_raw"],
                "deepseek_cleaned": segment.get("deepseek_cleaned"),
                "gemini_cleaned": segment.get("gemini_cleaned"),
                "review_flags": segment["review_flags"],
            }
        )
    review_path = OUTPUT_DIR / "review_queue.jsonl"
    review_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in review_rows), encoding="utf-8"
    )
    manifest = {
        "jobs_requested": len(job_ids),
        "jobs_completed": sum(
            job["gemini_success"] == job["total_segments"] for job in per_job
        ),
        "total_segments": len(all_segments),
        "gemini_success": sum(segment.get("gemini_status") == "success" for _, segment in all_segments),
        "gemini_failed": sum(segment.get("gemini_status") == "failed" for _, segment in all_segments),
        "gemini_pending": sum(segment.get("gemini_status") == "pending" for _, segment in all_segments),
        "deepseek_gemini_same": sum(segment.get("deepseek_gemini_same") is True for _, segment in all_segments),
        "deepseek_gemini_disagree": sum(
            "deepseek_gemini_disagree" in segment.get("review_flags", []) for _, segment in all_segments
        ),
        "gemini_uncertain": sum(
            "gemini_uncertain" in segment.get("review_flags", []) for _, segment in all_segments
        ),
        "technical_term_changed": sum(
            "technical_term_changed" in segment.get("review_flags", []) for _, segment in all_segments
        ),
        "review_queue_count": len(review_rows),
        "batches_total": batches_total,
        "batches_failed": 0,
        "provider": provider,
        "gemini_model": model_name,
        "jobs": per_job,
    }
    # A failed batch can span many segments; derive an exact count from the shared error marker.
    failed_errors = {
        (job_id, segment.get("gemini_error"))
        for job_id, segment in all_segments
        if segment.get("gemini_status") == "failed"
    }
    manifest["batches_failed"] = len(failed_errors)
    _write_json(OUTPUT_DIR / "manifest.json", manifest)
    return manifest


def _select_job_ids(value: str | None) -> list[str]:
    if value is None:
        return list(JOB_IDS)
    if value not in JOB_IDS:
        raise ValueError(f"--job-id must be one of the fixed 10 IDs: {value}")
    return [value]


def _duration_summary(batches: list[Batch]) -> str:
    durations = sorted(batch.duration_ms / 1000 for batch in batches)
    if not durations:
        return "0 batches"
    median = durations[len(durations) // 2]
    return (
        f"min={durations[0]:.1f}s median={median:.1f}s max={durations[-1]:.1f}s "
        f"total={sum(durations) / 3600:.2f}h"
    )


def run(args: argparse.Namespace) -> int:
    job_ids = _select_job_ids(args.job_id)
    sources = _load_sources(job_ids)
    object_keys = _resolve_audio_jobs(job_ids)
    existing_outputs: dict[str, dict[str, Any] | None] = {}
    all_batches: list[Batch] = []
    for job_id in job_ids:
        output_path = OUTPUT_DIR / f"{job_id}.json"
        existing = json.loads(output_path.read_text(encoding="utf-8")) if output_path.is_file() else None
        existing_outputs[job_id] = existing
        skip = set() if args.force else _successful_ids(existing, sources[job_id])
        all_batches.extend(_build_batches(sources[job_id], skip_ids=skip))

    print("Curator Gemini relabel plan\n")
    print(f"Jobs             : {len(job_ids)}")
    print(f"Segments         : {sum(source['segment_count'] for source in sources.values())}")
    print(f"Pending batches  : {len(all_batches)}")
    print(f"Batch duration   : {_duration_summary(all_batches)}")
    oversized = [batch for batch in all_batches if batch.duration_ms > MAX_BATCH_AUDIO_MS]
    if oversized:
        print(
            f"Oversized singles: {len(oversized)} "
            "(source segments exceed 180s and cannot be split without breaking 1:1 mapping)"
        )
    print(f"Provider/model   : {args.provider} / {args.model}")
    print(f"Audio keys found : {len(object_keys)}/{len(job_ids)}")
    if args.dry_run:
        print("\nDry run: no audio downloaded, no Gemini calls, no output written.")
        return 0

    key_name = {
        "deepgram": "DEEPGRAM_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "gemini": "GEMINI_API_KEY",
    }[args.provider]
    api_key = os.getenv(key_name, "").strip()
    if not api_key:
        raise RuntimeError(f"{key_name} is required for a real relabel run")
    selected = all_batches[: args.max_batches] if args.max_batches is not None else all_batches
    selected_by_job: dict[str, list[Batch]] = {job_id: [] for job_id in job_ids}
    for batch in selected:
        selected_by_job[batch.job_id].append(batch)

    glossary = GLOSSARY_PATH.read_text(encoding="utf-8")
    tech_terms = TECH_TERMS_PATH.read_text(encoding="utf-8")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for job_id in job_ids:
        source = sources[job_id]
        output = _initial_output(source, existing_outputs[job_id], args.force)
        batches = selected_by_job[job_id]
        if batches:
            with tempfile.TemporaryDirectory(prefix=f"curator-gemini-{job_id[:8]}-") as tmp:
                temp_dir = Path(tmp)
                try:
                    original = _download_original(object_keys[job_id], temp_dir)
                except Exception as exc:
                    LOGGER.error("Audio download failed for %s: %s", job_id[:8], _redact_secrets(exc))
                    for batch in batches:
                        _apply_batch_result(output, batch, exc)
                else:
                    clips: dict[int, Path] = {}
                    runnable: list[Batch] = []
                    for batch in batches:
                        try:
                            clips[batch.index] = _clip_audio(original, batch, temp_dir)
                        except Exception as exc:
                            LOGGER.error(
                                "Clip %s/%s failed: %s",
                                job_id[:8],
                                batch.index,
                                _redact_secrets(exc),
                            )
                            _apply_batch_result(output, batch, exc)
                        else:
                            runnable.append(batch)
                    with ThreadPoolExecutor(max_workers=args.max_concurrency) as executor:
                        futures = {
                            executor.submit(
                                _label_batch,
                                batch,
                                clips[batch.index],
                                provider=args.provider,
                                model_name=args.model,
                                api_key=api_key,
                                glossary=glossary,
                                tech_terms=tech_terms,
                                timeout=args.timeout,
                            ): batch
                            for batch in runnable
                        }
                        for future in as_completed(futures):
                            batch = futures[future]
                            try:
                                result: dict[str, dict[str, Any]] | Exception = future.result()
                                LOGGER.info(
                                    "Batch %s/%s succeeded (%d segments)",
                                    job_id[:8],
                                    batch.index,
                                    len(batch.segments),
                                )
                            except Exception as exc:
                                result = exc
                                LOGGER.error(
                                    "Batch %s/%s failed: %s",
                                    job_id[:8],
                                    batch.index,
                                    _redact_secrets(exc),
                                )
                            _apply_batch_result(output, batch, result)
                            _validate_source_preserved(source, output)
                            _write_json(OUTPUT_DIR / f"{job_id}.json", output)
        _validate_source_preserved(source, output)
        _write_json(OUTPUT_DIR / f"{job_id}.json", output)

    manifest = _write_review_and_manifest(job_ids, args.provider, args.model, len(all_batches))
    print("\nGemini relabel result")
    print(f"Batches attempted : {len(selected)}")
    print(f"Gemini success    : {manifest['gemini_success']}")
    print(f"Gemini failed     : {manifest['gemini_failed']}")
    print(f"Gemini pending    : {manifest['gemini_pending']}")
    print(f"Review queue      : {manifest['review_queue_count']}")
    print("Output            : curator_finetune/data/workshop_gemini/")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Relabel Curator workshop segments from audio")
    parser.add_argument("--dry-run", action="store_true", help="Plan only; no download, API call, or output")
    parser.add_argument("--resume", action="store_true", help="Skip successful segments (also the safe default)")
    parser.add_argument("--force", action="store_true", help="Relabel successful segments again")
    parser.add_argument("--job-id", help="Process one of the fixed 10 audio_job_ids")
    parser.add_argument("--max-batches", type=int, help="Maximum Gemini calls across selected jobs")
    parser.add_argument("--max-concurrency", type=int, default=MAX_CONCURRENCY, choices=(1, 2))
    parser.add_argument("--timeout", type=int, default=300, help="Seconds per Gemini API operation")
    parser.add_argument(
        "--provider",
        choices=("gemini", "openrouter", "deepgram"),
        default=os.getenv("RELABEL_PROVIDER", "gemini"),
    )
    parser.add_argument(
        "--model",
        help="Provider model name; defaults from GEMINI_MODEL/OPENROUTER_MODEL/DEEPGRAM_MODEL",
    )
    parser.add_argument("--verbose", action="store_true")
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.model is None:
        args.model = {
            "deepgram": os.getenv("DEEPGRAM_MODEL", DEFAULT_DEEPGRAM_MODEL),
            "openrouter": os.getenv("OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL),
            "gemini": os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
        }[args.provider]
    if args.force and args.resume:
        raise SystemExit("--force and --resume are mutually exclusive")
    if args.max_batches is not None and args.max_batches < 1:
        raise SystemExit("--max-batches must be at least 1")
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    try:
        return run(args)
    except Exception as exc:
        LOGGER.error("%s: %s", type(exc).__name__, _redact_secrets(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
