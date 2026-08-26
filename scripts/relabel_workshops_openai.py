#!/usr/bin/env python3
"""Build Workshop Teacher V1 with preserved Gemini labels and OpenAI audio labels.

This offline dataset tool never writes to the production database or source datasets.
It reuses the historical workshop relabel infrastructure for source validation,
production-block reconstruction, storage download, FFmpeg clipping, and batching.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import re
import sys
import tempfile
import time
from collections import Counter
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.relabel_workshops_gemini import (  # noqa: E402
    GLOSSARY_PATH,
    JOB_IDS,
    SOURCE_KEYS,
    TECH_TERMS_PATH,
    Batch,
    _blocks_for_source,
    _clip_audio,
    _download_original,
    _load_sources,
    _normalized,
    _redact_secrets,
    _resolve_audio_jobs,
)
from scripts.relabel_workshops_gemini import (  # noqa: E402
    _label_batch as _historical_label_batch,
)

LOGGER = logging.getLogger("curator-openai")
FILTER_DIR = REPO_ROOT / "curator_finetune/data/curator_workshop_filtered_v1"
AUDIT_DIR = REPO_ROOT / "curator_finetune/data/audit_v1"
OUTPUT_DIR = REPO_ROOT / "curator_finetune/data/workshop_openai_v1"
DEFAULT_MODEL = "gpt-audio-1.5"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
OPENAI_API_BASE_URL = "https://api.openai.com/v1"
MAX_SEGMENTS_PER_BATCH = 8
MAX_BATCH_AUDIO_MS = 180_000
MAX_RETRIES = 3

CANONICAL_PROMPT = """You are a Vietnamese ASR transcript correction specialist.

You are given:
1. ORIGINAL AUDIO;
2. PhoWhisper raw transcript;
3. an earlier DeepSeek correction;
4. neighboring transcript segments;
5. project glossary and technical vocabulary.

The ORIGINAL AUDIO is the highest source of truth.

TASK:
For every input segment, produce the most faithful transcript of what was actually spoken.

Correct Vietnamese ASR recognition errors, English technical words pronounced with
Vietnamese phonetics, abbreviations, product/model/framework names, punctuation,
capitalization, and numbers/dates/time only when justified by audio.

STRICT RULES:
- DO NOT summarize, paraphrase, improve the speaker's idea, or invent information.
- DO NOT remove spoken repetitions for style.
- DO NOT merge or split segments. Preserve IDs and order exactly.
- Return one non-empty output for every input segment.
- Preserve natural spoken Vietnamese, dialect, and fillers when genuinely spoken.
- DeepSeek and PhoWhisper are hints only. If they disagree with audio, follow audio.
- Never invent a plausible technical term merely because it fits the topic.
- Preserve model/version numbers unless the audio clearly says something else.

Technical examples include agent, multi-agent, memory, isolated, LLM, API, pipeline,
context, context window, token, caching, RAG, DeepSeek, Gemini, Claude, Qwen, OpenAI,
GPT, FastAPI, Scrum, Agile, and Product Owner. These examples are not a dictionary.

Return JSON only in this exact shape:
{"segments":[{"id":"S1","text":"...","uncertain":false,"uncertain_spans":[]}]}
"""

TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ỹ]+(?:[./_+#-][0-9A-Za-zÀ-ỹ]+)*", re.UNICODE)
NUMBER_RE = re.compile(r"(?<!\w)\d+(?:[.,:/%-]\d+)*(?!\w)")
LATIN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9.+#/_-]*\b")
SEVERE_AUDIT_REASONS = {
    "number_tokens_changed",
    "technical_term_changed_low_similarity",
    "unsupported_introduced_technical_token",
}


@dataclass(slots=True)
class UsageTotals:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    audio_tokens: int = 0

    def add(self, usage: Any) -> None:
        self.requests += 1
        if usage is None:
            return
        self.input_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
        self.total_tokens += int(getattr(usage, "total_tokens", 0) or 0)
        details = getattr(usage, "prompt_tokens_details", None)
        self.audio_tokens += int(getattr(details, "audio_tokens", 0) or 0)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _load_quality_rows() -> dict[tuple[str, str], dict[str, Any]]:
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for tier in ("green", "yellow", "red"):
        for row in _read_jsonl(FILTER_DIR / f"{tier}.jsonl"):
            key = (str(row["audio_job_id"]), str(row["segment_id"]))
            if key in rows:
                raise ValueError(f"Duplicate filtered record: {key}")
            rows[key] = row
    return rows


def _load_severe_audit_keys() -> set[tuple[str, str]]:
    severe: set[tuple[str, str]] = set()
    for filename in ("suspicious_workshop.jsonl", "rejected_workshop.jsonl"):
        for row in _read_jsonl(AUDIT_DIR / filename):
            reasons = set(row.get("audit_reasons") or [])
            if filename.startswith("rejected") or reasons & SEVERE_AUDIT_REASONS:
                severe.add((str(row["audio_job_id"]), str(row["segment_id"])))
    return severe


def _actual_provider(row: dict[str, Any]) -> str:
    providers = [row.get("teacher_provider"), row.get("label_provider")]
    normalized = {str(value).casefold() for value in providers if value}
    if len(normalized) > 1:
        raise ValueError(f"Conflicting provider metadata for {row.get('audio_job_id')} {row.get('segment_id')}")
    if not normalized:
        raise ValueError(f"Missing provider metadata for {row.get('audio_job_id')} {row.get('segment_id')}")
    return normalized.pop()


def _classification(row: dict[str, Any], _severe_keys: set[tuple[str, str]]) -> str:
    provider = _actual_provider(row)
    status = str(row.get("teacher_status") or row.get("gemini_status") or "success").casefold()
    if (
        provider == "gemini"
        and status == "success"
        and isinstance(row.get("teacher_cleaned"), str)
        and row["teacher_cleaned"].strip()
    ):
        return "KEEP_EXISTING_GEMINI"
    if provider == "deepgram":
        return "REPLACE_DEEPGRAM"
    return "REPLACE_SUSPICIOUS_GEMINI"


def _validate_quality_against_sources(
    sources: dict[str, dict[str, Any]], rows: dict[tuple[str, str], dict[str, Any]]
) -> None:
    source_keys = {
        (job_id, str(segment["segment_id"]))
        for job_id, source in sources.items()
        for segment in source["segments"]
    }
    expected_count = sum(int(source["segment_count"]) for source in sources.values())
    if len(source_keys) != expected_count:
        raise ValueError(
            f"Expected {expected_count} unique source segments, found {len(source_keys)}"
        )
    if set(rows) != source_keys:
        missing = sorted(source_keys - set(rows))
        extra = sorted(set(rows) - source_keys)
        raise ValueError(f"Filtered/source mismatch: missing={missing[:5]} extra={extra[:5]}")
    for job_id, source in sources.items():
        for segment in source["segments"]:
            row = rows[(job_id, str(segment["segment_id"]))]
            for key in SOURCE_KEYS:
                if key in row and row.get(key) != segment.get(key):
                    raise ValueError(f"Source mismatch {job_id} {segment['segment_id']} field={key}")


def _build_openai_batches(
    source: dict[str, Any], openai_ids: set[str], completed_ids: set[str]
) -> list[Batch]:
    wanted = openai_ids - completed_ids
    batches: list[Batch] = []
    for block_id, block_segments in _blocks_for_source(source):
        current: list[dict[str, Any]] = []
        for segment in block_segments:
            if segment["segment_id"] not in wanted:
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


def _existing_output(job_id: str) -> dict[str, Any] | None:
    path = OUTPUT_DIR / f"{job_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _completed_teacher_ids(
    existing: dict[str, Any] | None,
    source: dict[str, Any],
    *,
    required_provider: str | None = None,
) -> set[str]:
    if not existing:
        return set()
    by_id = {str(row.get("segment_id")): row for row in existing.get("segments", [])}
    completed: set[str] = set()
    for original in source["segments"]:
        row = by_id.get(str(original["segment_id"]))
        if not row:
            continue
        for key in SOURCE_KEYS:
            if row.get(key) != original.get(key):
                raise ValueError(f"Resume source mismatch {source['audio_job_id']} {original['segment_id']} {key}")
        if (
            row.get("teacher_status") == "success"
            and row.get("teacher_provider") in {"openai", "gemini"}
            and (
                required_provider is None
                or row.get("teacher_provider") == required_provider
            )
            and isinstance(row.get("teacher_cleaned"), str)
            and row["teacher_cleaned"].strip()
        ):
            completed.add(str(original["segment_id"]))
    return completed


def _allowed_terms(glossary: str, tech_terms: str) -> set[str]:
    values = set()
    for token in TOKEN_RE.findall(glossary + "\n" + tech_terms + "\n" + CANONICAL_PROMPT):
        values.add(token.casefold())
    return values


def _prompt(batch: Batch, source: dict[str, Any], glossary: str, tech_terms: str) -> str:
    all_segments = source["segments"]
    positions = {str(segment["segment_id"]): index for index, segment in enumerate(all_segments)}
    first = positions[batch.ids[0]]
    last = positions[batch.ids[-1]]
    neighbors = all_segments[max(0, first - 2) : first] + all_segments[last + 1 : last + 3]
    lines = [CANONICAL_PROMPT, f"PRODUCTION BLOCK: {batch.block_id}", "TARGET SEGMENTS:"]
    for segment in batch.segments:
        lines.extend(
            [
                f"[{segment['segment_id']}] {int(segment['start_ms']) - batch.start_ms}-{int(segment['end_ms']) - batch.start_ms} ms",
                f"PhoWhisper: {json.dumps(segment['text_raw'], ensure_ascii=False)}",
                f"DeepSeek: {json.dumps(segment.get('deepseek_cleaned'), ensure_ascii=False)}",
            ]
        )
    lines.append("NEIGHBORING CONTEXT (context only; do not output these IDs):")
    for segment in neighbors:
        lines.append(f"[{segment['segment_id']}] {json.dumps(segment.get('deepseek_cleaned') or segment['text_raw'], ensure_ascii=False)}")
    lines.extend(["PROJECT GLOSSARY:", glossary, "TECHNICAL TERMS:", tech_terms])
    return "\n".join(lines)


def _parse_response(raw: str, expected_ids: list[str]) -> dict[str, dict[str, Any]]:
    candidate = raw.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
    payload = json.loads(candidate)
    items = payload.get("segments") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("OpenAI response has no segments array")
    ids = [item.get("id") for item in items if isinstance(item, dict)]
    if len(items) != len(expected_ids) or ids != expected_ids:
        raise ValueError(f"OpenAI IDs mismatch: expected {expected_ids}, got {ids}")
    labels: dict[str, dict[str, Any]] = {}
    for item in items:
        text_value = item.get("text")
        spans = item.get("uncertain_spans", [])
        if not isinstance(text_value, str) or not text_value.strip():
            raise ValueError(f"OpenAI returned empty text for {item.get('id')}")
        if not isinstance(spans, list) or not all(isinstance(value, str) for value in spans):
            raise ValueError(f"Invalid uncertain_spans for {item.get('id')}")
        labels[str(item["id"])] = {
            "text": text_value,
            "uncertain": bool(item.get("uncertain", False)),
            "uncertain_spans": spans,
        }
    return labels


def _openai_once(client: Any, model: str, clip: Path, prompt: str, timeout: int) -> tuple[str, Any]:
    response = client.chat.completions.create(
        model=model,
        modalities=["text"],
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": base64.b64encode(clip.read_bytes()).decode("ascii"),
                            "format": "mp3",
                        },
                    },
                ],
            }
        ],
        temperature=0,
        timeout=timeout,
    )
    content = response.choices[0].message.content
    if not isinstance(content, str):
        raise ValueError("OpenAI response has no text content")
    return content, response.usage


def _label_batch(
    client: Any, model: str, clip: Path, prompt: str, expected_ids: list[str], timeout: int, usage: UsageTotals
) -> dict[str, dict[str, Any]]:
    repair = "\n\nREPAIR: Your previous response was invalid. Return only valid JSON with exactly the requested IDs in the original order."
    last_error: Exception | None = None
    for validation_attempt in range(2):
        for api_attempt in range(1, MAX_RETRIES + 1):
            try:
                raw, request_usage = _openai_once(
                    client, model, clip, prompt + (repair if validation_attempt else ""), timeout
                )
                usage.add(request_usage)
                return _parse_response(raw, expected_ids)
            except (json.JSONDecodeError, ValueError) as exc:
                last_error = exc
                break
            except Exception as exc:
                last_error = exc
                status = getattr(exc, "status_code", None)
                if status in {400, 401, 403, 404, 402}:
                    raise
                if api_attempt < MAX_RETRIES:
                    time.sleep(2 ** (api_attempt - 1))
                else:
                    raise
    raise RuntimeError(f"Invalid OpenAI JSON after repair retry: {last_error}")


def _gemini_label_batch(
    batch: Batch,
    clip: Path,
    model: str,
    api_key: str,
    glossary: str,
    tech_terms: str,
    timeout: int,
) -> dict[str, dict[str, Any]]:
    return _historical_label_batch(
        batch,
        clip,
        provider="gemini",
        model_name=model,
        api_key=api_key,
        glossary=glossary,
        tech_terms=tech_terms,
        timeout=timeout,
    )


def _numbers(value: str | None) -> list[str]:
    return NUMBER_RE.findall(value or "")


def _latin_terms(value: str | None) -> set[str]:
    return {token.casefold() for token in LATIN_RE.findall(value or "")}


def _validators(
    source: dict[str, Any], label: dict[str, Any], allowed: set[str], context_text: str
) -> dict[str, Any]:
    raw = str(source["text_raw"])
    target = str(label["text"])
    norm_raw = _normalized(raw)
    norm_target = _normalized(target)
    similarity = SequenceMatcher(None, norm_raw, norm_target, autojunk=False).ratio()
    ratio = len(target.strip()) / max(1, len(raw.strip()))
    introduced = _latin_terms(target) - _latin_terms(raw)
    context_terms = _latin_terms(context_text)
    unsupported = sorted(term for term in introduced if term not in allowed and term not in context_terms)
    flags: list[str] = []
    if len(raw.strip()) <= 20 and len(target.strip()) >= 80:
        flags.append("very_short_raw_to_very_long_target")
    if ratio > 3.0:
        flags.append("length_ratio_above_3")
    if similarity < 0.45:
        flags.append("similarity_below_0.45")
    if _numbers(raw) != _numbers(target):
        flags.append("unsupported_number_or_model_change")
    if label["uncertain"]:
        flags.append("openai_uncertain")
    if ratio < 0.55:
        flags.append("large_deletion")
    if ratio > 1.8:
        flags.append("large_insertion")
    if similarity < 0.60 and 0.55 <= ratio <= 1.8:
        flags.append("possible_paraphrase")
    if unsupported:
        flags.append("unsupported_introduced_technical_term")
    return {
        "text_similarity": round(similarity, 4),
        "raw_target_length_ratio": round(ratio, 4),
        "numbers_before": _numbers(raw),
        "numbers_after": _numbers(target),
        "introduced_latin_terms": sorted(introduced),
        "unsupported_introduced_latin_terms": unsupported,
        "teacher_changed_from_raw": norm_raw != norm_target,
        "deepseek_teacher_same": _normalized(source.get("deepseek_cleaned")) == norm_target,
        "review_flags": flags,
    }


def _initial_output(
    source: dict[str, Any], quality: dict[tuple[str, str], dict[str, Any]], severe: set[tuple[str, str]], existing: dict[str, Any] | None, force: bool
) -> dict[str, Any]:
    existing_by_id = {str(row.get("segment_id")): row for row in (existing or {}).get("segments", [])}
    segments = []
    for original in source["segments"]:
        segment_id = str(original["segment_id"])
        row = quality[(source["audio_job_id"], segment_id)]
        classification = _classification(row, severe)
        prior = existing_by_id.get(segment_id)
        if classification == "KEEP_EXISTING_GEMINI":
            segments.append(
                {
                    **original,
                    "historical_gemini_cleaned": row.get("teacher_cleaned"),
                    "teacher_cleaned": row["teacher_cleaned"],
                    "teacher_provider": "gemini",
                    "teacher_model": row.get("teacher_model"),
                    "teacher_status": "success",
                    "teacher_uncertain": False,
                    "teacher_uncertain_spans": [],
                    "selection_class": classification,
                    "review_flags": list(row.get("review_flags") or []),
                }
            )
        elif (
            prior
            and not force
            and prior.get("teacher_provider") in {"openai", "gemini"}
            and prior.get("teacher_status") == "success"
        ):
            segments.append(prior)
        else:
            segments.append(
                {
                    **original,
                    "historical_teacher_cleaned": row.get("teacher_cleaned"),
                    "historical_teacher_provider": row.get("teacher_provider"),
                    "historical_teacher_model": row.get("teacher_model"),
                    "teacher_cleaned": None,
                    "teacher_provider": "openai",
                    "teacher_model": None,
                    "teacher_status": "pending",
                    "teacher_uncertain": False,
                    "teacher_uncertain_spans": [],
                    "selection_class": classification,
                    "review_flags": [],
                }
            )
    return {
        "audio_job_id": source["audio_job_id"],
        "title": source.get("title", ""),
        "segment_count": len(segments),
        "segments": segments,
    }


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _apply_result(
    output: dict[str, Any],
    batch: Batch,
    result: dict[str, dict[str, Any]] | Exception,
    provider: str,
    model: str,
    allowed: set[str],
) -> None:
    by_id = {str(row["segment_id"]): row for row in output["segments"]}
    context_text = " ".join(str(segment.get("deepseek_cleaned") or segment["text_raw"]) for segment in batch.segments)
    for source in batch.segments:
        target = by_id[str(source["segment_id"])]
        if isinstance(result, Exception):
            target.update(
                {
                    "teacher_cleaned": None,
                    "teacher_provider": provider,
                    "teacher_model": model,
                    "teacher_status": "failed",
                    "teacher_error": (
                        f"batch {batch.index}: {type(result).__name__}: {_redact_secrets(result)}"
                    )[:500],
                    "review_flags": [f"{provider}_batch_failed"],
                }
            )
            continue
        label = result[str(source["segment_id"])]
        target.pop("teacher_error", None)
        target.update(
            {
                "teacher_cleaned": label["text"],
                "teacher_provider": provider,
                "teacher_model": model,
                "teacher_status": "success",
                "teacher_uncertain": label["uncertain"],
                "teacher_uncertain_spans": label["uncertain_spans"],
                **_validators(source, label, allowed, context_text),
            }
        )


def _validate_output(source: dict[str, Any], output: dict[str, Any]) -> None:
    if output.get("segment_count") != len(source["segments"]) or len(output.get("segments", [])) != len(source["segments"]):
        raise ValueError(f"Output count mismatch for {source['audio_job_id']}")
    expected_ids = [str(segment["segment_id"]) for segment in source["segments"]]
    actual_ids = [str(segment.get("segment_id")) for segment in output["segments"]]
    if actual_ids != expected_ids or len(set(actual_ids)) != len(actual_ids):
        raise ValueError(f"Output ID/order mismatch for {source['audio_job_id']}")
    for original, target in zip(source["segments"], output["segments"], strict=True):
        for key in SOURCE_KEYS:
            if target.get(key) != original.get(key):
                raise ValueError(f"Output changed source {source['audio_job_id']} {original['segment_id']} {key}")


def _write_manifest(
    job_ids: list[str],
    canonical_batches_total: int,
    last_run_batches_attempted: int,
    usage: UsageTotals,
) -> dict[str, Any]:
    all_rows: list[tuple[str, dict[str, Any]]] = []
    jobs = []
    for job_id in job_ids:
        payload = _existing_output(job_id)
        if not payload:
            continue
        rows = payload["segments"]
        all_rows.extend((job_id, row) for row in rows)
        jobs.append(
            {
                "audio_job_id": job_id,
                "total_segments": len(rows),
                "kept_existing_gemini": sum(row.get("selection_class") == "KEEP_EXISTING_GEMINI" for row in rows),
                "openai_success": sum(row.get("teacher_provider") == "openai" and row.get("teacher_status") == "success" for row in rows),
                "openai_failed": sum(row.get("teacher_provider") == "openai" and row.get("teacher_status") == "failed" for row in rows),
                "openai_pending": sum(row.get("teacher_provider") == "openai" and row.get("teacher_status") == "pending" for row in rows),
            }
        )
    review_rows = [
        {
            "audio_job_id": job_id,
            "segment_id": row["segment_id"],
            "start_ms": row["start_ms"],
            "end_ms": row["end_ms"],
            "text_raw": row["text_raw"],
            "deepseek_cleaned": row.get("deepseek_cleaned"),
            "teacher_cleaned": row.get("teacher_cleaned"),
            "teacher_provider": row.get("teacher_provider"),
            "review_flags": row.get("review_flags") or [],
        }
        for job_id, row in all_rows
        if row.get("review_flags")
    ]
    review_path = OUTPUT_DIR / "review_queue.jsonl"
    temp = review_path.with_suffix(".jsonl.tmp")
    temp.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in review_rows), encoding="utf-8")
    temp.replace(review_path)
    provider_distribution = Counter(
        str(row.get("teacher_provider") or "missing") for _, row in all_rows if row.get("teacher_status") == "success"
    )
    manifest = {
        "version": "workshop_teacher_openai_v1",
        "total_segments": len(all_rows),
        "kept_existing_gemini": sum(row.get("selection_class") == "KEEP_EXISTING_GEMINI" for _, row in all_rows),
        "openai_requested": sum(row.get("teacher_provider") == "openai" for _, row in all_rows),
        "openai_success": sum(row.get("teacher_provider") == "openai" and row.get("teacher_status") == "success" for _, row in all_rows),
        "openai_failed": sum(row.get("teacher_provider") == "openai" and row.get("teacher_status") == "failed" for _, row in all_rows),
        "openai_pending": sum(row.get("teacher_provider") == "openai" and row.get("teacher_status") == "pending" for _, row in all_rows),
        "openai_uncertain": sum(row.get("teacher_provider") == "openai" and row.get("teacher_uncertain") is True for _, row in all_rows),
        "provider_distribution": dict(sorted(provider_distribution.items())),
        "teacher_policy": {
            "KEEP_EXISTING_GEMINI": ["gemini"],
            "REPLACE_DEEPGRAM": ["gemini", "openai"],
            "note": (
                "Gemini fallback is explicitly approved for records where OpenAI "
                "repair could not be completed."
            ),
        },
        "replace_deepgram_total": sum(
            row.get("selection_class") == "REPLACE_DEEPGRAM"
            for _, row in all_rows
        ),
        "replace_deepgram_openai": sum(
            row.get("selection_class") == "REPLACE_DEEPGRAM"
            and row.get("teacher_provider") == "openai"
            and row.get("teacher_status") == "success"
            for _, row in all_rows
        ),
        "replace_deepgram_gemini_fallback": sum(
            row.get("selection_class") == "REPLACE_DEEPGRAM"
            and row.get("teacher_provider") == "gemini"
            and row.get("teacher_status") == "success"
            for _, row in all_rows
        ),
        "batches_total": canonical_batches_total,
        "batches_completed": canonical_batches_total
        - len(
            {
                (job_id, row.get("teacher_error"))
                for job_id, row in all_rows
                if row.get("teacher_status") == "failed"
            }
        ),
        "batches_failed": len({(job_id, row.get("teacher_error")) for job_id, row in all_rows if row.get("teacher_status") == "failed"}),
        "last_run_batches_attempted": last_run_batches_attempted,
        "review_queue_count": len(review_rows),
        "usage_complete": False,
        "usage": None,
        "usage_note": (
            "Historical API retries and token usage were not persisted for every run; "
            "cumulative usage cannot be reconstructed exactly."
        ),
        "last_run_usage": asdict(usage),
        "jobs": jobs,
    }
    _atomic_json(OUTPUT_DIR / "manifest.json", manifest)
    return manifest


def _plan(
    sources: dict[str, dict[str, Any]],
    quality: dict[tuple[str, str], dict[str, Any]],
    severe: set[tuple[str, str]],
    force: bool,
    repair_non_openai: bool = False,
) -> tuple[dict[str, int | float], list[Batch], dict[str, list[Batch]]]:
    classifications = Counter(_classification(row, severe) for row in quality.values())
    all_batches: list[Batch] = []
    by_job: dict[str, list[Batch]] = {}
    per_job: dict[str, dict[str, int]] = {}
    for job_id, source in sources.items():
        openai_ids = {
            str(segment["segment_id"])
            for segment in source["segments"]
            if _classification(quality[(job_id, str(segment["segment_id"]))], severe) != "KEEP_EXISTING_GEMINI"
        }
        completed = (
            set()
            if force
            else _completed_teacher_ids(
                _existing_output(job_id),
                source,
                required_provider="openai" if repair_non_openai else None,
            )
        )
        batches = _build_openai_batches(source, openai_ids, completed)
        by_job[job_id] = batches
        all_batches.extend(batches)
        per_job[job_id] = {
            "total": len(source["segments"]),
            "keep": len(source["segments"]) - len(openai_ids),
            "openai": len(openai_ids),
            "completed": len(completed & openai_ids),
            "pending_batches": len(batches),
        }
    stats: dict[str, int | float] = {
        "total_segments": sum(source["segment_count"] for source in sources.values()),
        "keep_existing_gemini": classifications["KEEP_EXISTING_GEMINI"],
        "replace_deepgram": classifications["REPLACE_DEEPGRAM"],
        "replace_suspicious_gemini": classifications["REPLACE_SUSPICIOUS_GEMINI"],
        "openai_segments": classifications["REPLACE_DEEPGRAM"] + classifications["REPLACE_SUSPICIOUS_GEMINI"],
        "estimated_batches": len(all_batches),
        "audio_hours": round(sum(batch.duration_ms for batch in all_batches) / 3_600_000, 4),
    }
    print("Workshop OpenAI V1 relabel plan\n")
    for key, value in stats.items():
        print(f"{key:<32} {value}")
    print("\nPer job")
    for job_id in JOB_IDS:
        if job_id in per_job:
            item = per_job[job_id]
            print(f"{job_id} total={item['total']} keep={item['keep']} openai={item['openai']} completed={item['completed']} batches={item['pending_batches']}")
    oversized = sum(batch.duration_ms > MAX_BATCH_AUDIO_MS for batch in all_batches)
    if oversized:
        print(f"\nOversized single-segment batches: {oversized}")
    return stats, all_batches, by_job


def _print_comparisons(attempted: list[tuple[Batch, dict[str, Any]]]) -> None:
    print("\nSmoke-test comparison")
    for batch, output in attempted:
        by_id = {str(row["segment_id"]): row for row in output["segments"]}
        print(f"\nBATCH {batch.job_id[:8]}/{batch.index} ({', '.join(batch.ids)})")
        for source in batch.segments:
            row = by_id[str(source["segment_id"])]
            print(f"\nSEGMENT {source['segment_id']}")
            print(f"PhoWhisper: {source['text_raw']}")
            print(f"DeepSeek: {source.get('deepseek_cleaned')}")
            print(f"Old teacher/provider: {row.get('historical_teacher_cleaned')} / {row.get('historical_teacher_provider')}")
            print(f"OpenAI: {row.get('teacher_cleaned')}")
            print(f"Flags: {', '.join(row.get('review_flags') or []) or 'none'}")


def _canonical_batch_count(
    sources: dict[str, dict[str, Any]],
    quality: dict[tuple[str, str], dict[str, Any]],
    severe: set[tuple[str, str]],
) -> int:
    total = 0
    for job_id, source in sources.items():
        replace_ids = {
            str(segment["segment_id"])
            for segment in source["segments"]
            if _classification(
                quality[(job_id, str(segment["segment_id"]))], severe
            )
            != "KEEP_EXISTING_GEMINI"
        }
        total += len(_build_openai_batches(source, replace_ids, set()))
    return total


def run(args: argparse.Namespace) -> int:
    job_ids = [args.job_id] if args.job_id else list(JOB_IDS)
    sources = _load_sources(job_ids)
    quality = _load_quality_rows()
    quality = {key: value for key, value in quality.items() if key[0] in job_ids}
    severe = _load_severe_audit_keys()
    _validate_quality_against_sources(sources, quality)
    stats, all_batches, by_job = _plan(
        sources,
        quality,
        severe,
        args.force,
        repair_non_openai=args.repair_non_openai,
    )
    canonical_batches_total = _canonical_batch_count(sources, quality, severe)
    if args.plan_only:
        print("\nPlan only: no audio download, output write, or OpenAI API request.")
        return 0

    load_dotenv(REPO_ROOT / ".env", override=False)
    key_name = "OPENAI_API_KEY" if args.provider == "openai" else "GEMINI_API_KEY"
    api_key = os.getenv(key_name, "").strip()
    if not api_key:
        raise RuntimeError(f"{key_name} is required for a real relabel run")
    client: Any = None
    if args.provider == "openai":
        from openai import OpenAI

        # Production intentionally uses OPENAI_BASE_URL for its DeepSeek-compatible
        # client. This dataset tool must never inherit that provider override.
        client = OpenAI(
            api_key=api_key,
            base_url=OPENAI_API_BASE_URL,
            timeout=args.timeout,
        )
        try:
            # Lightweight, non-generation availability check before paid audio requests.
            client.models.retrieve(args.model)
        except Exception as exc:
            raise RuntimeError(
                f"OpenAI model availability check failed for {args.model}: {_redact_secrets(exc)}"
            ) from exc

    selected = all_batches[: args.max_batches] if args.max_batches is not None else all_batches
    selected_keys = {(batch.job_id, batch.index) for batch in selected}
    object_keys = _resolve_audio_jobs(sorted({batch.job_id for batch in selected})) if selected else {}
    glossary = GLOSSARY_PATH.read_text(encoding="utf-8")
    tech_terms = TECH_TERMS_PATH.read_text(encoding="utf-8")
    allowed = _allowed_terms(glossary, tech_terms)
    usage = UsageTotals()
    attempted: list[tuple[Batch, dict[str, Any]]] = []
    success_batches = 0
    failed_batches = 0
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    for job_id in job_ids:
        source = sources[job_id]
        output = _initial_output(source, quality, severe, _existing_output(job_id), args.force)
        batches = [batch for batch in by_job[job_id] if (batch.job_id, batch.index) in selected_keys]
        if batches:
            with tempfile.TemporaryDirectory(prefix=f"curator-openai-{job_id[:8]}-") as temp_name:
                temp_dir = Path(temp_name)
                try:
                    original = _download_original(object_keys[job_id], temp_dir)
                except Exception as exc:
                    for batch in batches:
                        _apply_result(
                            output, batch, exc, args.provider, args.model, allowed
                        )
                        failed_batches += 1
                else:
                    for batch in batches:
                        try:
                            clip = _clip_audio(original, batch, temp_dir)
                            if args.provider == "gemini":
                                result = _gemini_label_batch(
                                    batch,
                                    clip,
                                    args.model,
                                    api_key,
                                    glossary,
                                    tech_terms,
                                    args.timeout,
                                )
                                usage.requests += 1
                            else:
                                result = _label_batch(
                                    client,
                                    args.model,
                                    clip,
                                    _prompt(batch, source, glossary, tech_terms),
                                    batch.ids,
                                    args.timeout,
                                    usage,
                                )
                        except Exception as exc:
                            LOGGER.error(
                                "Batch %s/%s failed: %s",
                                job_id[:8],
                                batch.index,
                                _redact_secrets(exc),
                            )
                            _apply_result(
                                output, batch, exc, args.provider, args.model, allowed
                            )
                            failed_batches += 1
                        else:
                            _apply_result(
                                output, batch, result, args.provider, args.model, allowed
                            )
                            success_batches += 1
                        _validate_output(source, output)
                        _atomic_json(OUTPUT_DIR / f"{job_id}.json", output)
                        attempted.append((batch, output))
        _validate_output(source, output)
        _atomic_json(OUTPUT_DIR / f"{job_id}.json", output)

    manifest = _write_manifest(
        job_ids,
        canonical_batches_total,
        len(selected),
        usage,
    )
    print("\nOpenAI smoke/run result")
    print(f"Provider/model    : {args.provider} / {args.model}")
    print(f"Batches attempted : {len(selected)}")
    print(f"Successful batches: {success_batches}")
    print(f"Failed batches    : {failed_batches}")
    print(f"Segments processed: {sum(len(batch.segments) for batch in selected)}")
    print(f"Usage             : {json.dumps(asdict(usage), ensure_ascii=False)}")
    print(f"OpenAI success    : {manifest['openai_success']}")
    print(f"OpenAI pending    : {manifest['openai_pending']}")
    print(f"Review queue      : {manifest['review_queue_count']}")
    _print_comparisons(attempted)
    return 0 if failed_batches == 0 else 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-only", action="store_true", help="No download, output write, or API call")
    parser.add_argument("--resume", action="store_true", help="Skip successful OpenAI segments (safe default)")
    parser.add_argument("--force", action="store_true", help="Relabel successful OpenAI segments again")
    parser.add_argument("--job-id", choices=JOB_IDS)
    parser.add_argument("--max-batches", type=int, help="Hard maximum number of paid audio batches")
    parser.add_argument("--provider", choices=("openai", "gemini"), default="openai")
    parser.add_argument(
        "--repair-non-openai",
        action="store_true",
        help=(
            "Only relabel REPLACE_DEEPGRAM records whose current successful "
            "teacher is not OpenAI"
        ),
    )
    parser.add_argument("--model")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--verbose", action="store_true")
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.model is None:
        args.model = (
            os.getenv("OPENAI_AUDIO_MODEL", DEFAULT_MODEL)
            if args.provider == "openai"
            else os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        )
    if args.force and args.resume:
        raise SystemExit("--force and --resume are mutually exclusive")
    if args.repair_non_openai and args.provider != "openai":
        raise SystemExit("--repair-non-openai requires --provider openai")
    if args.max_batches is not None and args.max_batches < 1:
        raise SystemExit("--max-batches must be at least 1")
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    try:
        return run(args)
    except Exception as exc:
        LOGGER.error("%s: %s", type(exc).__name__, _redact_secrets(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
