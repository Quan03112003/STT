#!/usr/bin/env python3
"""Deterministically audit Curator workshop/public training candidates.

This script is read-only with respect to source datasets. It writes only audit_v1
artifacts and deliberately does not build train/dev files or start training.
"""

from __future__ import annotations

import argparse
import hashlib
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
DEFAULT_WORKSHOP = (
    REPO_ROOT / "Finetune/_shared/corpus/curator_workshop_filtered_v1/train_candidates_green.jsonl"
)
DEFAULT_PUBLIC = REPO_ROOT / "Finetune/_shared/corpus/public_v1"
DEFAULT_OUTPUT = REPO_ROOT / "Finetune/_shared/corpus/audit_v1"
GLOSSARY = REPO_ROOT / "data/glossary.txt"
TECH_TERMS = REPO_ROOT / "data/tech_terms.txt"

DANGEROUS_FLAGS = {
    "deepgram_no_words_aligned",
    "gemini_failed",
    "missing_teacher_target",
    "failed_alignment",
    "alignment_failed",
}
TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ỹ]+(?:[./_-][0-9A-Za-zÀ-ỹ]+)*", re.UNICODE)
NUMBER_RE = re.compile(r"(?<!\w)\d+(?:[.,/%-]\d+)*(?!\w)")
KNOWN_VALID_TECH_TERMS = {
    "agent",
    "multi-agent",
    "memory",
    "isolated",
    "llm",
    "api",
    "pipeline",
    "deepseek",
    "gemini",
    "claude",
    "qwen",
    "context",
    "window",
    "token",
    "caching",
    "rag",
    "fastapi",
    "scrum",
    "agile",
    "product",
    "owner",
}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSONL at {path}:{line_number}: {exc}") from exc
    return rows


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def normalized_tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).casefold()
    return TOKEN_RE.findall(text)


def normalized_identity(text: str) -> str:
    return " ".join(normalized_tokens(text))


def text_similarity(raw: str, target: str) -> float:
    return SequenceMatcher(None, normalized_tokens(raw), normalized_tokens(target), autojunk=False).ratio()


def length_ratio(raw: str, target: str) -> float:
    raw_length = len(raw.strip())
    target_length = len(target.strip())
    if min(raw_length, target_length) == 0:
        return math.inf
    return max(raw_length, target_length) / min(raw_length, target_length)


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return round(ordered[lower], 6)
    value = ordered[lower] * (upper - position) + ordered[upper] * (position - lower)
    return round(value, 6)


def distribution(values: list[float]) -> dict[str, float | None]:
    return {
        "min": percentile(values, 0.0),
        "p05": percentile(values, 0.05),
        "p25": percentile(values, 0.25),
        "median": percentile(values, 0.50),
        "p75": percentile(values, 0.75),
        "p95": percentile(values, 0.95),
        "max": percentile(values, 1.0),
    }


def valid_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def load_allowed_terms() -> set[str]:
    terms: set[str] = set(KNOWN_VALID_TECH_TERMS)
    for path in (GLOSSARY, TECH_TERMS):
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            terms.update(normalized_tokens(line))
    return set(terms)


def introduced_technical_tokens(raw: str, target: str, allowed: set[str]) -> list[str]:
    raw_tokens = set(normalized_tokens(raw))
    introduced: set[str] = set()
    for original in TOKEN_RE.findall(target):
        normalized = original.casefold()
        if normalized in raw_tokens or normalized in allowed:
            continue
        if all(character.isdigit() or character in ".,/%-" for character in original):
            continue
        looks_technical = (
            any(character.isdigit() for character in original)
            or any(character in original for character in ".-_/" )
            or (len(original) >= 2 and original.isupper())
            or (len(original) >= 2 and original[0].isupper() and any(c.isupper() for c in original[1:]))
        )
        if looks_technical:
            introduced.add(original)
    return sorted(introduced, key=lambda token: (token.casefold(), token))


def audit_workshop(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    rows = read_jsonl(path)
    allowed_terms = load_allowed_terms()
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    suspicious: list[dict[str, Any]] = []
    seen_db_ids: set[str] = set()
    seen_fingerprints: set[str] = set()
    similarities: list[float] = []
    ratios: list[float] = []
    identity_count = 0
    provider_counts: Counter[str] = Counter()
    job_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()

    for source_index, row in enumerate(rows, 1):
        raw = row.get("text_raw")
        target = row.get("final_target")
        provider = row.get("teacher_provider") or row.get("label_provider")
        model = row.get("teacher_model") or row.get("label_model")
        hard_reasons: list[str] = []
        suspicious_reasons: list[str] = []

        if not valid_uuid(row.get("segment_db_id")):
            hard_reasons.append("invalid_segment_db_id")
        if not valid_uuid(row.get("audio_job_id")):
            hard_reasons.append("invalid_audio_job_id")
        if not re.fullmatch(r"S[1-9]\d*", str(row.get("segment_id") or "")):
            hard_reasons.append("invalid_segment_id")
        if not isinstance(row.get("start_ms"), (int, float)) or not isinstance(row.get("end_ms"), (int, float)):
            hard_reasons.append("invalid_timestamps")
        elif row["start_ms"] >= row["end_ms"]:
            hard_reasons.append("start_not_before_end")
        if not isinstance(raw, str) or not raw.strip():
            hard_reasons.append("empty_text_raw")
        if not isinstance(target, str) or not target.strip():
            hard_reasons.append("missing_final_target")
        if not provider or not model:
            hard_reasons.append("missing_provider_provenance")
        if str(row.get("quality_tier") or "").casefold() != "green":
            hard_reasons.append("non_green_tier_leak")

        db_id = str(row.get("segment_db_id") or "")
        if db_id in seen_db_ids:
            hard_reasons.append("duplicate_segment_db_id")
        seen_db_ids.add(db_id)
        fingerprint = hashlib.sha256(
            json.dumps(
                [row.get("audio_job_id"), row.get("segment_id"), raw, target],
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        if fingerprint in seen_fingerprints:
            hard_reasons.append("duplicate_training_record")
        seen_fingerprints.add(fingerprint)

        flags = {str(flag) for flag in row.get("review_flags") or []}
        dangerous = sorted(flags & DANGEROUS_FLAGS)
        if dangerous:
            hard_reasons.extend(f"dangerous_flag:{flag}" for flag in dangerous)

        similarity = text_similarity(raw or "", target or "")
        ratio = length_ratio(raw or "", target or "")
        similarities.append(similarity)
        ratios.append(ratio)
        if normalized_identity(raw or "") == normalized_identity(target or ""):
            identity_count += 1
        if ratio > 3.0:
            hard_reasons.append("length_ratio_above_3")
        if similarity < 0.45:
            hard_reasons.append("text_similarity_below_0.45")
        stored_similarity = row.get("text_similarity")
        if "large_edit" in flags and isinstance(stored_similarity, (int, float)) and stored_similarity < 0.60:
            hard_reasons.append("large_edit_very_low_similarity")
        confidence = row.get("teacher_confidence")
        if (
            provider == "deepgram"
            and "deepgram_low_confidence" in flags
            and isinstance(confidence, (int, float))
            and confidence < 0.75
            and similarity < 0.75
        ):
            hard_reasons.append("deepgram_low_confidence_strong_disagreement")

        raw_numbers = NUMBER_RE.findall(raw or "")
        target_numbers = NUMBER_RE.findall(target or "")
        if raw_numbers != target_numbers:
            suspicious_reasons.append("number_tokens_changed")
        introduced = introduced_technical_tokens(raw or "", target or "", allowed_terms)
        if introduced:
            suspicious_reasons.append("unsupported_introduced_technical_token")
        if "technical_term_changed" in flags and similarity < 0.70:
            suspicious_reasons.append("technical_term_changed_low_similarity")

        audit = dict(row)
        audit.update(
            {
                "audit_source_file": path.relative_to(REPO_ROOT).as_posix(),
                "audit_source_line": source_index,
                "raw_char_count": len((raw or "").strip()),
                "target_char_count": len((target or "").strip()),
                "length_ratio": round(ratio, 6) if math.isfinite(ratio) else None,
                "audit_text_similarity": round(similarity, 6),
                "raw_numbers": raw_numbers,
                "target_numbers": target_numbers,
                "introduced_technical_tokens": introduced,
                "audit_reasons": sorted(set(hard_reasons + suspicious_reasons)),
            }
        )
        provider_counts[str(provider or "missing")] += 1
        job_counts[str(row.get("audio_job_id") or "missing")] += 1
        reason_counts.update(audit["audit_reasons"])
        if hard_reasons:
            audit["audit_disposition"] = "rejected"
            rejected.append(audit)
        elif suspicious_reasons:
            audit["audit_disposition"] = "suspicious_manual_review"
            suspicious.append(audit)
        else:
            audit["audit_disposition"] = "accepted"
            accepted.append(audit)

    stats = {
        "source_file": path.relative_to(REPO_ROOT).as_posix(),
        "original_candidates": len(rows),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "suspicious": len(suspicious),
        "identity_light_edit_count": identity_count,
        "identity_light_edit_percentage": round(100 * identity_count / len(rows), 4) if rows else 0.0,
        "similarity_percentiles": distribution(similarities),
        "length_ratio_percentiles": distribution([value for value in ratios if math.isfinite(value)]),
        "provider_distribution": dict(sorted(provider_counts.items())),
        "workshop_distribution": dict(sorted(job_counts.items())),
        "reason_counts": dict(reason_counts.most_common()),
    }
    return accepted, rejected, suspicious, stats


def audit_public(root: Path) -> dict[str, Any]:
    selected_path = root / "manifests/selected_samples.jsonl"
    pairs_path = root / "phowhisper_output/public_pairs.jsonl"
    selected = read_jsonl(selected_path)
    pairs = read_jsonl(pairs_path)
    available_sources = sorted({str(row.get("source")) for row in selected if row.get("source")})
    if not pairs_path.is_file():
        return {
            "PUBLIC_DATA_READY": False,
            "available_sources": available_sources,
            "selected_audio_records": len(selected),
            "ready_pairs": 0,
            "accepted": 0,
            "rejected": 0,
            "not_ready_sources": available_sources,
            "reason": "phowhisper_output/public_pairs.jsonl does not exist",
        }

    selected_by_id = {row.get("sample_id"): row for row in selected}
    seen: set[str] = set()
    accepted = 0
    rejected = 0
    rejection_reasons: Counter[str] = Counter()
    for pair in pairs:
        reasons = []
        sample_id = pair.get("sample_id")
        source = selected_by_id.get(sample_id)
        if not sample_id or sample_id in seen:
            reasons.append("missing_or_duplicate_sample_id")
        seen.add(str(sample_id))
        if source is None:
            reasons.append("missing_selected_provenance")
        else:
            audio = REPO_ROOT / str(source.get("audio_path") or "")
            if not audio.is_file():
                reasons.append("missing_audio")
            if not isinstance(source.get("duration_seconds"), (int, float)) or source["duration_seconds"] <= 0:
                reasons.append("invalid_duration")
            if not source.get("source_split") or not source.get("license"):
                reasons.append("missing_split_or_license")
        if pair.get("phowhisper_status") != "success":
            reasons.append("phowhisper_not_success")
        if not str(pair.get("text_raw") or "").strip():
            reasons.append("empty_text_raw")
        reference = pair.get("text_reference")
        if not str(reference or "").strip():
            reasons.append("empty_text_reference")
        if reasons:
            rejected += 1
            rejection_reasons.update(reasons)
        else:
            accepted += 1
    return {
        "PUBLIC_DATA_READY": bool(pairs) and rejected == 0,
        "available_sources": available_sources,
        "selected_audio_records": len(selected),
        "ready_pairs": len(pairs),
        "accepted": accepted,
        "rejected": rejected,
        "not_ready_sources": [] if pairs else available_sources,
        "rejection_reasons": dict(rejection_reasons.most_common()),
    }


def run(args: argparse.Namespace) -> int:
    args.output.mkdir(parents=True, exist_ok=True)
    accepted, rejected, suspicious, workshop = audit_workshop(args.workshop)
    public = audit_public(args.public_root)

    hard_failures = []
    if rejected:
        hard_failures.append(f"{len(rejected)} workshop candidates failed hard deterministic checks")
    if suspicious:
        hard_failures.append(f"{len(suspicious)} workshop candidates require unresolved manual review")
    report = {
        "version": "curator_training_audit_v1",
        "seed": 42,
        "audit_status": "FAIL" if hard_failures else "PASS",
        "training_allowed": not hard_failures,
        "hard_gate_failures": hard_failures,
        "workshop": workshop,
        "public": public,
        "final_dataset_created": False,
        "training_started": False,
        "policy": {
            "yellow_or_red_allowed": False,
            "suspicious_records_allowed": False,
            "public_selected_audio_is_training_ready": False,
        },
    }
    write_jsonl(args.output / "accepted_workshop.jsonl", accepted)
    write_jsonl(args.output / "rejected_workshop.jsonl", rejected)
    write_jsonl(args.output / "suspicious_workshop.jsonl", suspicious)
    (args.output / "audit_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    print("Curator training dataset audit")
    print(f"DATA AUDIT       : {report['audit_status']}")
    print(f"Workshop input   : {workshop['original_candidates']}")
    print(f"Accepted         : {workshop['accepted']}")
    print(f"Rejected         : {workshop['rejected']}")
    print(f"Suspicious       : {workshop['suspicious']}")
    print(f"Public ready     : {public['PUBLIC_DATA_READY']}")
    print(f"Public pairs     : {public['ready_pairs']}")
    print(f"Output           : {args.output.relative_to(REPO_ROOT)}")
    if hard_failures:
        print("STOP: hard quality gates failed; no dataset build or training was started.")
    return 0 if not hard_failures else 2


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workshop", type=Path, default=DEFAULT_WORKSHOP)
    parser.add_argument("--public-root", type=Path, default=DEFAULT_PUBLIC)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    args.workshop = args.workshop.expanduser().resolve()
    args.public_root = args.public_root.expanduser().resolve()
    args.output = args.output.expanduser().resolve()
    return args


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
