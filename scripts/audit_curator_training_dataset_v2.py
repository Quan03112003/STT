#!/usr/bin/env python3
"""Audit the canonical Workshop Teacher V1 dataset from scratch.

This audit ignores historical GREEN/YELLOW/RED tiers and historical review flags.
It reads workshop_openai_v1 plus the immutable workshop_export source and writes
only audit_v2 artifacts. It never calls a teacher API or starts training.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import unicodedata
import uuid
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = REPO_ROOT / "Finetune/_shared/corpus/workshop_openai_v1"
DEFAULT_SOURCE = REPO_ROOT / "Finetune/_shared/corpus/workshop_export"
DEFAULT_OUTPUT = REPO_ROOT / "Finetune/_shared/corpus/audit_v2"
GLOSSARY_PATH = REPO_ROOT / "data/glossary.txt"
TECH_TERMS_PATH = REPO_ROOT / "data/tech_terms.txt"

TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ỹ]+(?:[./_+#-][0-9A-Za-zÀ-ỹ]+)*", re.UNICODE)
NUMBER_RE = re.compile(r"(?<!\w)\d+(?:[.,:/%-]\d+)*(?!\w)")
LATIN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9.+#/_-]*\b")
MODEL_RE = re.compile(
    r"\b(?:gpt|gemini|claude|deepseek|qwen|llama|nova)[-\s]?[A-Za-z0-9.:-]*\b",
    re.IGNORECASE,
)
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
VALID_TECH_TERMS = {
    "agent",
    "context",
    "repository",
    "decision",
    "session",
    "heading",
    "hierarchical",
    "rag",
    "scrum",
    "master",
    "agile",
    "login",
    "user",
    "multi-agent",
    "memory",
    "isolated",
    "llm",
    "api",
    "pipeline",
    "token",
    "caching",
    "deepseek",
    "gemini",
    "claude",
    "qwen",
    "openai",
    "gpt",
    "fastapi",
    "product",
    "owner",
}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read valid JSON: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"Expected JSON object: {path}")
    return payload


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )


def _normalized_tokens(value: str) -> list[str]:
    return TOKEN_RE.findall(unicodedata.normalize("NFC", value).casefold())


def _identity(value: str) -> str:
    return " ".join(_normalized_tokens(value))


def _similarity(raw: str, target: str) -> float:
    return SequenceMatcher(
        None,
        _normalized_tokens(raw),
        _normalized_tokens(target),
        autojunk=False,
    ).ratio()


def _length_ratio(raw: str, target: str) -> float:
    return len(target.strip()) / max(1, len(raw.strip()))


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return round(ordered[lower], 6)
    return round(
        ordered[lower] * (upper - position)
        + ordered[upper] * (position - lower),
        6,
    )


def _distribution(values: list[float]) -> dict[str, float | None]:
    return {
        "min": _percentile(values, 0),
        "p05": _percentile(values, 0.05),
        "median": _percentile(values, 0.5),
        "p95": _percentile(values, 0.95),
        "max": _percentile(values, 1),
    }


def _valid_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _allowed_terms() -> set[str]:
    allowed = set(VALID_TECH_TERMS)
    for path in (GLOSSARY_PATH, TECH_TERMS_PATH):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                allowed.update(_normalized_tokens(line))
    return allowed


def _latin_terms(value: str) -> set[str]:
    return {token.casefold() for token in LATIN_RE.findall(value)}


def _introduced_terms(
    raw: str,
    target: str,
    context: str,
    allowed: set[str],
) -> tuple[list[str], list[str]]:
    introduced = _latin_terms(target) - _latin_terms(raw)
    context_terms = _latin_terms(context)
    unsupported = {
        term
        for term in introduced
        if term not in context_terms and term not in allowed
    }
    return sorted(introduced), sorted(unsupported)


def _model_tokens(value: str) -> list[str]:
    return [" ".join(match.split()).casefold() for match in MODEL_RE.findall(value)]


def _load_jobs(directory: Path) -> dict[str, dict[str, Any]]:
    jobs: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        if path.name == "manifest.json":
            continue
        payload = _read_json(path)
        job_id = str(payload.get("audio_job_id") or "")
        if not job_id or job_id in jobs:
            raise RuntimeError(f"Missing/duplicate audio_job_id in {path}")
        jobs[job_id] = payload
    return jobs


def audit(
    input_dir: Path,
    source_dir: Path,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, Any],
]:
    current_jobs = _load_jobs(input_dir)
    source_jobs = _load_jobs(source_dir)
    allowed = _allowed_terms()
    accepted: list[dict[str, Any]] = []
    suspicious: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    hard_reasons: Counter[str] = Counter()
    review_reasons: Counter[str] = Counter()
    provider_counts: Counter[str] = Counter()
    selection_counts: Counter[str] = Counter()
    job_counts: Counter[str] = Counter()
    similarities: list[float] = []
    ratios: list[float] = []
    seen_db_ids: set[str] = set()
    seen_job_segment_ids: set[tuple[str, str]] = set()
    source_total = sum(len(job.get("segments") or []) for job in source_jobs.values())

    missing_jobs = sorted(set(source_jobs) - set(current_jobs))
    extra_jobs = sorted(set(current_jobs) - set(source_jobs))

    for job_id in sorted(set(source_jobs) | set(current_jobs)):
        current = current_jobs.get(job_id)
        source = source_jobs.get(job_id)
        if current is None or source is None:
            continue
        source_segments = source.get("segments") or []
        current_segments = current.get("segments") or []
        source_by_id = {str(row.get("segment_id")): row for row in source_segments}
        expected_ids = [f"S{index}" for index in range(1, len(source_segments) + 1)]
        actual_ids = [str(row.get("segment_id")) for row in current_segments]
        job_structure_reasons: list[str] = []
        if current.get("segment_count") != len(current_segments):
            job_structure_reasons.append("segment_count_mismatch")
        if len(current_segments) != len(source_segments):
            job_structure_reasons.append("source_segment_count_loss")
        if actual_ids != expected_ids:
            job_structure_reasons.append("segment_id_sequence_mismatch")

        for index, row in enumerate(current_segments):
            segment_id = str(row.get("segment_id") or "")
            source_row = source_by_id.get(segment_id)
            hard = list(job_structure_reasons)
            review: list[str] = []
            raw = row.get("text_raw")
            target = row.get("teacher_cleaned")
            provider = str(row.get("teacher_provider") or "")
            model = str(row.get("teacher_model") or "")
            status = str(row.get("teacher_status") or "")
            selection = str(row.get("selection_class") or "")

            if source_row is None:
                hard.append("segment_missing_from_source")
            else:
                for key in SOURCE_KEYS:
                    if row.get(key) != source_row.get(key):
                        hard.append(f"source_field_changed:{key}")
            if not _valid_uuid(row.get("segment_db_id")):
                hard.append("invalid_segment_db_id")
            if not _valid_uuid(job_id):
                hard.append("invalid_audio_job_id")
            if not re.fullmatch(r"S[1-9]\d*", segment_id):
                hard.append("invalid_segment_id")
            timestamps = (row.get("start_ms"), row.get("end_ms"))
            if not all(isinstance(value, (int, float)) for value in timestamps):
                hard.append("invalid_timestamps")
            elif timestamps[0] >= timestamps[1]:
                hard.append("start_not_before_end")
            if not isinstance(raw, str) or not raw.strip():
                hard.append("empty_text_raw")
                raw = raw if isinstance(raw, str) else ""
            if not isinstance(target, str) or not target.strip():
                hard.append("missing_teacher_target")
                target = target if isinstance(target, str) else ""
            if status != "success":
                hard.append("failed_teacher_call")
            if not provider or not model:
                hard.append("missing_teacher_provenance")
            if selection == "KEEP_EXISTING_GEMINI" and provider != "gemini":
                hard.append("unresolved_provenance_keep_not_gemini")
            elif selection == "REPLACE_DEEPGRAM" and provider not in {
                "openai",
                "gemini",
            }:
                hard.append("unresolved_provenance_replace_teacher_not_approved")
            elif selection not in {"KEEP_EXISTING_GEMINI", "REPLACE_DEEPGRAM"}:
                hard.append("invalid_selection_class")

            db_id = str(row.get("segment_db_id") or "")
            if db_id in seen_db_ids:
                hard.append("duplicate_segment_db_id")
            seen_db_ids.add(db_id)
            pair = (job_id, segment_id)
            if pair in seen_job_segment_ids:
                hard.append("duplicate_job_segment_id")
            seen_job_segment_ids.add(pair)

            similarity = _similarity(raw, target)
            ratio = _length_ratio(raw, target)
            raw_numbers = NUMBER_RE.findall(raw)
            target_numbers = NUMBER_RE.findall(target)
            raw_models = _model_tokens(raw)
            target_models = _model_tokens(target)
            previous = current_segments[max(0, index - 2) : index]
            following = current_segments[index + 1 : index + 3]
            context = " ".join(
                str(item.get("text_raw") or "") for item in previous + following
            )
            introduced, unsupported = _introduced_terms(
                raw, target, context, allowed
            )
            similarities.append(similarity)
            ratios.append(ratio)

            if ratio > 3.0:
                hard.append("very_large_insertion_ratio_above_3")
            elif ratio > 1.8:
                review.append("large_insertion")
            if ratio < 1 / 3:
                hard.append("very_large_deletion_ratio_below_0.333")
            elif ratio < 0.55:
                review.append("large_deletion")
            if similarity < 0.20:
                hard.append("severe_content_divergence")
            elif similarity < 0.45:
                review.append("low_text_similarity")
            if raw_models != target_models:
                review.append("model_token_changed")
                if similarity < 0.45:
                    hard.append("severe_model_hallucination_risk")
            if raw_numbers != target_numbers:
                review.append("number_tokens_changed")
                if similarity < 0.35 or ratio > 1.8 or ratio < 0.55:
                    hard.append("severe_number_hallucination_risk")
            if introduced:
                review.append("technical_terms_introduced")
            if unsupported:
                review.append("unsupported_technical_terms_require_audio_review")

            audit_row = dict(row)
            audit_row.update(
                {
                    "audio_job_id": job_id,
                    "audit_v2_source_file": f"{job_id}.json",
                    "audit_v2_source_index": index,
                    "audit_v2_ignored_historical_review_flags": True,
                    "audit_v2_text_similarity": round(similarity, 6),
                    "raw_target_length_ratio": round(ratio, 6),
                    "raw_numbers": raw_numbers,
                    "target_numbers": target_numbers,
                    "raw_model_tokens": raw_models,
                    "target_model_tokens": target_models,
                    "introduced_latin_terms": introduced,
                    "unsupported_introduced_latin_terms": unsupported,
                    "audit_v2_hard_reasons": sorted(set(hard)),
                    "audit_v2_review_reasons": sorted(set(review)),
                }
            )
            provider_counts[provider or "missing"] += 1
            selection_counts[selection or "missing"] += 1
            job_counts[job_id] += 1
            hard_reasons.update(audit_row["audit_v2_hard_reasons"])
            review_reasons.update(audit_row["audit_v2_review_reasons"])
            if hard:
                audit_row["audit_v2_disposition"] = "rejected"
                rejected.append(audit_row)
            elif review:
                audit_row["audit_v2_disposition"] = "suspicious_manual_review"
                suspicious.append(audit_row)
            else:
                audit_row["audit_v2_disposition"] = "accepted"
                accepted.append(audit_row)

    global_hard_reasons: list[str] = []
    if missing_jobs:
        global_hard_reasons.append("missing_source_jobs")
    if extra_jobs:
        global_hard_reasons.append("unexpected_extra_jobs")
    current_total = len(accepted) + len(suspicious) + len(rejected)
    if current_total != source_total:
        global_hard_reasons.append("source_total_not_fully_accounted")
    anomaly_count = sum(
        row.get("selection_class") == "REPLACE_DEEPGRAM"
        and (
            row.get("teacher_provider") not in {"openai", "gemini"}
            or row.get("teacher_status") != "success"
        )
        for rows in (accepted, suspicious, rejected)
        for row in rows
    )
    if anomaly_count:
        global_hard_reasons.append("replace_deepgram_unresolved_teacher_remaining")

    stats = {
        "version": "curator_workshop_audit_v2",
        "audit_status": (
            "FAIL" if rejected or global_hard_reasons else "PASS_WITH_REVIEW"
            if suspicious
            else "PASS"
        ),
        "training_allowed": not rejected
        and not suspicious
        and not global_hard_reasons,
        "source_jobs": len(source_jobs),
        "current_jobs": len(current_jobs),
        "source_segments": source_total,
        "current_segments": current_total,
        "accepted": len(accepted),
        "suspicious": len(suspicious),
        "rejected": len(rejected),
        "provider_distribution": dict(sorted(provider_counts.items())),
        "selection_distribution": dict(sorted(selection_counts.items())),
        "workshop_distribution": dict(sorted(job_counts.items())),
        "replace_deepgram_unresolved_teacher_remaining": anomaly_count,
        "approved_replace_deepgram_teachers": ["gemini", "openai"],
        "missing_jobs": missing_jobs,
        "extra_jobs": extra_jobs,
        "global_hard_fail_reasons": global_hard_reasons,
        "hard_fail_reason_counts": dict(hard_reasons.most_common()),
        "review_reason_counts": dict(review_reasons.most_common()),
        "similarity_percentiles": _distribution(similarities),
        "length_ratio_percentiles": _distribution(ratios),
        "historical_green_yellow_red_reused": False,
        "historical_review_queue_reused": False,
        "training_started": False,
    }
    return accepted, suspicious, rejected, stats


def run(args: argparse.Namespace) -> int:
    accepted, suspicious, rejected, report = audit(args.input, args.source)
    args.output.mkdir(parents=True, exist_ok=True)
    _write_jsonl(args.output / "accepted_workshop.jsonl", accepted)
    _write_jsonl(args.output / "suspicious_workshop.jsonl", suspicious)
    _write_jsonl(args.output / "rejected_workshop.jsonl", rejected)
    (args.output / "audit_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print("Curator Workshop Audit V2")
    print(f"Status      : {report['audit_status']}")
    print(f"Segments    : {report['current_segments']}/{report['source_segments']}")
    print(f"Accepted    : {report['accepted']}")
    print(f"Suspicious  : {report['suspicious']}")
    print(f"Rejected    : {report['rejected']}")
    print(
        "Anomalies   : "
        f"{report['replace_deepgram_unresolved_teacher_remaining']}"
    )
    print(f"Output      : {args.output.relative_to(REPO_ROOT)}")
    print("Training    : NOT STARTED")
    return 0 if not rejected and not report["global_hard_fail_reasons"] else 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    args.input = args.input.expanduser().resolve()
    args.source = args.source.expanduser().resolve()
    args.output = args.output.expanduser().resolve()
    return args


if __name__ == "__main__":
    raise SystemExit(run(_parser()))
