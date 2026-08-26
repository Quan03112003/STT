#!/usr/bin/env python3
"""Build and hard-audit the TRAIN-only Curator targeted repair dataset."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix
from transformers import AutoTokenizer


ROOT = Path(__file__).resolve().parents[1]
CURATOR_ROOT = ROOT / "Finetune/curator_finetune"
if not CURATOR_ROOT.exists():
    CURATOR_ROOT = ROOT / "curator_finetune"
SOURCE = CURATOR_ROOT / "data/curator_train_v2_it85"
WORKSHOP = CURATOR_ROOT / "data/workshop_final_v1"
PUBLIC = CURATOR_ROOT / "data/public_v1"
OUT = CURATOR_ROOT / "data/curator_repair_v1"
MODEL = "Qwen/Qwen2.5-7B-Instruct"
DEFAULT_TOKENIZER = ROOT / "Finetune/Curator-Final/curator-stage1-full-t4/curator_stage1_full/adapter"
SEED = 42
MAX_LENGTH = 2048
EXPOSURES = 160

A = "A_HARD_WORKSHOP_TECHNICAL"
B = "B_STRUCTURAL_MULTI_SEGMENT"
C = "C_WORKSHOP_IDENTITY_LIGHT"
D = "D_PUBLIC_REGULARIZER"
BUCKETS = (A, B, C, D)
MIX = {A: (0.55, 0.65), B: (0.15, 0.25), C: (0.08, 0.12), D: (0.08, 0.12)}
HINT_TERMS = {
    "agent", "task", "context", "repository", "technical design document", "implement",
    "output", "agent.md", "api", "mcp", "llm", "pipeline", "prompt", "code", "test",
    "unit test", "integration test", "model", "framework", "role", "memory", "tool",
    "documentation", "codebase", "multi-agent", "code review", "pull request",
}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows), encoding="utf-8")


def dump(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stable_hash(value: str) -> str:
    return hashlib.sha256(f"{SEED}:{value}".encode()).hexdigest()


def normalize_text(value: str) -> str:
    return re.sub(r"[^\w]+", " ", value.casefold(), flags=re.UNICODE).strip()


def joined(row: dict, key: str) -> str:
    return " ".join(str(segment.get("text", "")) for segment in row[key]).strip()


def distance(left: list[str], right: list[str]) -> int:
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        nxt = [i] + [0] * len(right)
        for j, b in enumerate(right, 1):
            nxt[j] = min(nxt[j - 1] + 1, row[j] + 1, row[j - 1] + (a != b))
        row = nxt
    return row[-1]


def sample_wer(row: dict) -> float:
    gold = normalize_text(joined(row, "target_segments")).split()
    raw = normalize_text(joined(row, "input_segments")).split()
    return distance(gold, raw) / max(1, len(gold))


def normalize_token_ids(value) -> list[int]:
    if hasattr(value, "ids"):
        value = value.ids
    elif isinstance(value, Mapping):
        value = value["input_ids"]
    elif hasattr(value, "input_ids"):
        value = value.input_ids
    if hasattr(value, "detach"):
        value = value.detach().cpu().tolist()
    elif hasattr(value, "tolist") and not isinstance(value, list):
        value = value.tolist()
    if value and isinstance(value[0], (list, tuple)):
        if len(value) != 1:
            raise ValueError("tokenizer returned more than one batch")
        value = value[0]
    return [int(item) for item in value]


def render_ids(tokenizer, messages: list[dict], *, generation_prompt: bool) -> list[int]:
    rendered = tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=generation_prompt,
    )
    return normalize_token_ids(tokenizer(rendered, add_special_tokens=False))


def token_audit(tokenizer, sft_row: dict) -> dict:
    messages = sft_row["messages"]
    prompt_ids = render_ids(tokenizer, messages[:-1], generation_prompt=True)
    full_ids = render_ids(tokenizer, messages, generation_prompt=False)
    prefix_ok = full_ids[: len(prompt_ids)] == prompt_ids
    supervised = len(full_ids) - len(prompt_ids) if prefix_ok else 0
    return {
        "sample_id": sft_row["sample_id"],
        "serialized_tokens": len(full_ids),
        "prompt_tokens": len(prompt_ids),
        "assistant_supervised_tokens": supervised,
        "prompt_supervised_tokens": 0 if prefix_ok else len(prompt_ids),
        "prefix_ok": prefix_ok,
        "failure": not prefix_ok or supervised <= 0,
    }


def load_terms() -> list[str]:
    terms = set(HINT_TERMS)
    for path in (ROOT / "data/glossary.txt", ROOT / "data/tech_terms.txt"):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            for token in re.findall(r"[A-Za-z][A-Za-z0-9.+/_-]*(?:\s+[A-Za-z][A-Za-z0-9.+/_-]*)?", line):
                normalized = normalize_text(token)
                if len(normalized) >= 2:
                    terms.add(normalized)
    return sorted(terms, key=lambda value: (-len(value.split()), -len(value), value))


def technical_corrections(row: dict, terms: list[str]) -> list[str]:
    gold = f" {normalize_text(joined(row, 'target_segments'))} "
    raw = f" {normalize_text(joined(row, 'input_segments'))} "
    found: list[str] = []
    occupied: list[tuple[int, int]] = []
    for term in terms:
        needle = f" {term} "
        start = gold.find(needle)
        if start < 0 or needle in raw:
            continue
        end = start + len(needle)
        if any(not (end <= left or start >= right) for left, right in occupied):
            continue
        occupied.append((start, end))
        found.append(term)
    return found


def number_or_case_signal(row: dict) -> bool:
    gold = joined(row, "target_segments")
    return bool(re.search(r"\d|\b[A-Z][A-Z0-9.+/-]{1,}\b", gold))


def candidate_entries(rows: list[dict], sft_by_id: dict[str, dict], tokenizer, terms: list[str]) -> tuple[list[dict], dict[str, dict]]:
    audits: dict[str, dict] = {}
    entries: list[dict] = []
    for row in rows:
        sample_id = row["sample_id"]
        audit = token_audit(tokenizer, sft_by_id[sample_id])
        audit["wer_raw_to_gold"] = sample_wer(row)
        audit["segment_count"] = len(row["input_segments"])
        audit["technical_corrections"] = technical_corrections(row, terms)
        audits[sample_id] = audit
        if audit["failure"] or audit["serialized_tokens"] > MAX_LENGTH:
            continue
        wer = audit["wer_raw_to_gold"]
        count = audit["segment_count"]
        tech = audit["technical_corrections"]
        if row["source_type"] == "workshop":
            if tech:
                score = 100 + 18 * len(tech) + 4 * sum(len(term.split()) for term in tech) + 12 * min(wer, 1) + count
                entries.append({"row": row, "bucket": A, "tokens": audit["assistant_supervised_tokens"], "score": score})
            if 3 <= count <= 8:
                score = 70 + 7 * count + min(audit["serialized_tokens"], 2048) / 512 + 2 * len(tech)
                entries.append({"row": row, "bucket": B, "tokens": audit["assistant_supervised_tokens"], "score": score})
            if wer <= 0.15:
                score = 60 + 30 * (0.15 - wer) / 0.15 + 4 * number_or_case_signal(row)
                entries.append({"row": row, "bucket": C, "tokens": audit["assistant_supervised_tokens"], "score": score})
        else:
            score = 55 + 25 * max(0, 0.30 - wer) / 0.30 + 6 * number_or_case_signal(row)
            entries.append({"row": row, "bucket": D, "tokens": audit["assistant_supervised_tokens"], "score": score})
    return entries, audits


def select(entries: list[dict]) -> list[dict]:
    size = len(entries)
    sample_ids = sorted({entry["row"]["sample_id"] for entry in entries})
    constraints: list[tuple[dict[int, float], float, float]] = []
    constraints.append(({index: 1.0 for index in range(size)}, EXPOSURES, EXPOSURES))
    by_id: dict[str, list[int]] = defaultdict(list)
    by_bucket: dict[str, list[int]] = defaultdict(list)
    for index, entry in enumerate(entries):
        by_id[entry["row"]["sample_id"]].append(index)
        by_bucket[entry["bucket"]].append(index)
    for sample_id in sample_ids:
        constraints.append(({index: 1.0 for index in by_id[sample_id]}, 0, 1))
    for bucket in BUCKETS:
        constraints.append(({index: 1.0 for index in by_bucket[bucket]}, 5, math.inf))
    all_token_coeff = {index: float(entry["tokens"]) for index, entry in enumerate(entries)}
    for bucket, (lower, upper) in MIX.items():
        lower_coeff = {index: (1.0 if entry["bucket"] == bucket else 0.0) * entry["tokens"] - lower * entry["tokens"] for index, entry in enumerate(entries)}
        upper_coeff = {index: (1.0 if entry["bucket"] == bucket else 0.0) * entry["tokens"] - upper * entry["tokens"] for index, entry in enumerate(entries)}
        constraints.append((lower_coeff, 0, math.inf))
        constraints.append((upper_coeff, -math.inf, 0))
    matrix = lil_matrix((len(constraints), size), dtype=float)
    lower_bounds, upper_bounds = [], []
    for row_index, (coefficients, lower, upper) in enumerate(constraints):
        for index, value in coefficients.items():
            matrix[row_index, index] = value
        lower_bounds.append(lower)
        upper_bounds.append(upper)
    objective = np.array([
        -entry["score"] + int(stable_hash(f"{entry['bucket']}:{entry['row']['sample_id']}")[:8], 16) / 2**32 * 1e-4
        for entry in entries
    ])
    result = milp(
        c=objective,
        integrality=np.ones(size),
        bounds=Bounds(np.zeros(size), np.ones(size)),
        constraints=LinearConstraint(matrix.tocsr(), np.array(lower_bounds), np.array(upper_bounds)),
        options={"time_limit": 60, "mip_rel_gap": 0},
    )
    if not result.success or result.x is None:
        raise RuntimeError(f"unable to select {EXPOSURES} compliant exposures: {result.message}")
    selected = [dict(entry) for entry, value in zip(entries, result.x) if value > 0.5]
    if len(selected) != EXPOSURES:
        raise RuntimeError(f"MILP returned {len(selected)} exposures, expected {EXPOSURES}")
    selected.sort(key=lambda entry: stable_hash(f"order:{entry['bucket']}:{entry['row']['sample_id']}"))
    return selected


def leakage_audit(selected_rows: list[dict], dev: list[dict]) -> dict:
    selected_ids = {row["sample_id"] for row in selected_rows}
    workshop_dev = [row for row in dev if row["source_type"] == "workshop"]
    public_dev = [row for row in dev if row["source_type"] == "public"]
    workshop_selected = [row for row in selected_rows if row["source_type"] == "workshop"]
    selected_pairs = {(normalize_text(joined(row, "input_segments")), normalize_text(joined(row, "target_segments"))) for row in selected_rows}
    workshop_dev_pairs = {(normalize_text(joined(row, "input_segments")), normalize_text(joined(row, "target_segments"))) for row in workshop_dev}
    public_dev_pairs = {(normalize_text(joined(row, "input_segments")), normalize_text(joined(row, "target_segments"))) for row in public_dev}
    manual = read_jsonl(WORKSHOP / "manual_review_remaining.jsonl")
    rejected = read_jsonl(WORKSHOP / "rejected_segments.jsonl")
    forbidden_segments = {(row["audio_job_id"], row["segment_id"]) for row in manual + rejected}
    workshop_leaks = [
        (row["source_id"], segment["id"])
        for row in workshop_selected
        for segment in row["input_segments"]
        if (row["source_id"], segment["id"]) in forbidden_segments
    ]
    suspicious = {row["sample_id"] for row in read_jsonl(PUBLIC / "audit/suspicious_pairs.jsonl")}
    rejected_public = {row["sample_id"] for row in read_jsonl(PUBLIC / "audit/rejected_pairs.jsonl")}
    accepted = {row["sample_id"]: row for row in read_jsonl(PUBLIC / "audit/accepted_pairs.jsonl")}
    selected_public = [row for row in selected_rows if row["source_type"] == "public"]
    public_bad = [
        row["sample_id"] for row in selected_public
        if row["sample_id"] in suspicious
        or row["sample_id"] in rejected_public
        or row["sample_id"] not in accepted
        or accepted[row["sample_id"]].get("phowhisper_status") != "success"
    ]
    workshop_dev_ids = {row["sample_id"] for row in workshop_dev}
    public_dev_ids = {row["sample_id"] for row in public_dev}
    workshop_dev_sources = {row["source_id"] for row in workshop_dev}
    workshop_dev_segments = {segment for row in workshop_dev for segment in row.get("segment_db_ids", [])}
    selected_segments = {segment for row in workshop_selected for segment in row.get("segment_db_ids", [])}
    return {
        "repair_train_vs_workshop_dev_sample_overlap": len(selected_ids & workshop_dev_ids),
        "repair_train_vs_public_dev_sample_overlap": len(selected_ids & public_dev_ids),
        "repair_train_vs_workshop_dev_content_overlap": len(selected_pairs & workshop_dev_pairs),
        "repair_train_vs_public_dev_content_overlap": len(selected_pairs & public_dev_pairs),
        "workshop_source_job_leakage": len({row["source_id"] for row in workshop_selected} & workshop_dev_sources),
        "workshop_segment_db_id_leakage": len(selected_segments & workshop_dev_segments),
        "manual_review_leakage": len(workshop_leaks),
        "rejected_workshop_leakage": len(workshop_leaks),
        "public_suspicious_rejected_or_failed_leakage": len(public_bad),
    }


def structure_audit(canonical: list[dict], sft: list[dict]) -> dict:
    counts = Counter()
    for row, serialized in zip(canonical, sft):
        input_ids = [segment.get("id") for segment in row.get("input_segments", [])]
        target_ids = [segment.get("id") for segment in row.get("target_segments", [])]
        counts["empty_raw"] += any(not str(segment.get("text", "")).strip() for segment in row.get("input_segments", []))
        counts["empty_target"] += any(not str(segment.get("text", "")).strip() for segment in row.get("target_segments", []))
        counts["gold_segment_count_mismatch"] += len(input_ids) != len(target_ids)
        counts["gold_segment_id_mismatch"] += set(input_ids) != set(target_ids)
        counts["gold_segment_order_mismatch"] += input_ids != target_ids
        try:
            parsed = json.loads(serialized["messages"][-1]["content"])
            assistant_ids = [segment.get("id") for segment in parsed["segments"]]
            counts["invalid_assistant_json_target"] += assistant_ids != target_ids
        except Exception:
            counts["invalid_assistant_json_target"] += 1
    return dict(counts)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokenizer", type=Path, default=DEFAULT_TOKENIZER)
    args = parser.parse_args()
    if OUT.exists() and any(OUT.iterdir()):
        raise SystemExit(f"refusing to overwrite existing repair dataset: {OUT}")
    OUT.mkdir(parents=True, exist_ok=True)
    tokenizer_source = args.tokenizer if args.tokenizer.exists() else MODEL
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_source, local_files_only=True)
    train = read_jsonl(SOURCE / "train.jsonl")
    train_sft = read_jsonl(SOURCE / "train_sft.jsonl")
    dev = read_jsonl(SOURCE / "dev.jsonl")
    sft_by_id = {row["sample_id"]: row for row in train_sft}
    if {row["sample_id"] for row in train} != set(sft_by_id):
        raise RuntimeError("canonical TRAIN and SFT TRAIN membership differ")
    terms = load_terms()
    entries, audits = candidate_entries(train, sft_by_id, tokenizer, terms)
    selected = select(entries)
    canonical_rows, sft_rows = [], []
    for entry in selected:
        source = entry["row"]
        metadata = {
            "original_sample_id": source["sample_id"],
            "repair_bucket": entry["bucket"],
            "repeat_index": 0,
        }
        canonical = dict(source)
        canonical["repair_metadata"] = metadata
        serialized = dict(sft_by_id[source["sample_id"]])
        serialized["repair_metadata"] = metadata
        canonical_rows.append(canonical)
        sft_rows.append(serialized)
    selected_audits = [audits[row["sample_id"]] for row in canonical_rows]
    bucket_tokens = Counter()
    bucket_rows = Counter()
    for row, audit in zip(canonical_rows, selected_audits):
        bucket = row["repair_metadata"]["repair_bucket"]
        bucket_tokens[bucket] += audit["assistant_supervised_tokens"]
        bucket_rows[bucket] += 1
    total_tokens = sum(bucket_tokens.values())
    percentages = {bucket: 100 * bucket_tokens[bucket] / total_tokens for bucket in BUCKETS}
    leakage = leakage_audit(canonical_rows, dev)
    structure = structure_audit(canonical_rows, sft_rows)
    hard = {
        "repair_records_not_160": abs(len(canonical_rows) - EXPOSURES),
        **structure,
        **leakage,
        "count_over_2048": sum(audit["serialized_tokens"] > MAX_LENGTH for audit in selected_audits),
        "prompt_truncation": 0,
        "target_truncation": 0,
        "mask_failures": sum(audit["failure"] for audit in selected_audits),
        "prompt_supervised_tokens": sum(audit["prompt_supervised_tokens"] for audit in selected_audits),
    }
    mix_failures = {
        bucket: not (100 * low <= percentages[bucket] <= 100 * high)
        for bucket, (low, high) in MIX.items()
    }
    if any(hard.values()) or any(mix_failures.values()):
        dump(OUT / "FAILED_AUDIT.json", {"hard_fail_counts": hard, "mix_failures": mix_failures})
        raise SystemExit(2)
    write_jsonl(OUT / "repair_train.jsonl", canonical_rows)
    write_jsonl(OUT / "repair_train_sft.jsonl", sft_rows)
    random_10 = sorted(canonical_rows, key=lambda row: stable_hash("mask-random:" + row["sample_id"]))[:10]
    hard_5 = [row for row in canonical_rows if row["repair_metadata"]["repair_bucket"] == A][:5]
    structural_5 = [row for row in canonical_rows if row["repair_metadata"]["repair_bucket"] == B][:5]
    longest = max(canonical_rows, key=lambda row: audits[row["sample_id"]]["serialized_tokens"])
    mask_groups = {
        "deterministic_random_10": [row["sample_id"] for row in random_10],
        "hard_technical_5": [row["sample_id"] for row in hard_5],
        "structural_5": [row["sample_id"] for row in structural_5],
        "longest": longest["sample_id"],
    }
    mining_report = {
        "candidate_assignment_counts": dict(Counter(entry["bucket"] for entry in entries)),
        "selected_row_counts": dict(bucket_rows),
        "selected_supervised_assistant_tokens": dict(bucket_tokens),
        "selected_supervised_token_percentages": percentages,
        "unique_original_examples": len({row["sample_id"] for row in canonical_rows}),
        "total_exposures": len(canonical_rows),
        "repeat_distribution": {"1": len(canonical_rows)},
        "technical_examples": [
            {
                "sample_id": row["sample_id"],
                "terms_missing_from_raw": audits[row["sample_id"]]["technical_corrections"],
                "raw": joined(row, "input_segments"),
                "gold": joined(row, "target_segments"),
            }
            for row in canonical_rows if row["repair_metadata"]["repair_bucket"] == A
        ],
    }
    length_report = {
        "max_seq_length": MAX_LENGTH,
        "count": len(selected_audits),
        "min_serialized_tokens": min(audit["serialized_tokens"] for audit in selected_audits),
        "median_serialized_tokens": statistics.median(audit["serialized_tokens"] for audit in selected_audits),
        "p95_serialized_tokens": sorted(audit["serialized_tokens"] for audit in selected_audits)[math.ceil(0.95 * len(selected_audits)) - 1],
        "max_serialized_tokens": max(audit["serialized_tokens"] for audit in selected_audits),
        "count_over_2048": 0,
        "prompt_truncation": 0,
        "target_truncation": 0,
        "longest_sample_id": longest["sample_id"],
        "masking_audit_groups": mask_groups,
        "mask_failures": 0,
        "assistant_supervised_tokens_min": min(audit["assistant_supervised_tokens"] for audit in selected_audits),
        "prompt_supervised_tokens": 0,
    }
    source_paths = [
        SOURCE / "train.jsonl", SOURCE / "train_sft.jsonl", SOURCE / "dev.jsonl",
        ROOT / "data/glossary.txt", ROOT / "data/tech_terms.txt",
        WORKSHOP / "manual_review_remaining.jsonl", WORKSHOP / "rejected_segments.jsonl",
        PUBLIC / "audit/accepted_pairs.jsonl", PUBLIC / "audit/suspicious_pairs.jsonl", PUBLIC / "audit/rejected_pairs.jsonl",
    ]
    source_manifest = {
        "version": "curator_repair_v1",
        "source_dataset": "curator_train_v2_it85",
        "source_dataset_manifest_sha256": sha256(SOURCE / "manifest.json"),
        "source_sha256": {str(path.relative_to(ROOT)): sha256(path) for path in source_paths},
        "selection_seed": SEED,
        "selection_method": "deterministic SciPy/HiGHS binary optimization over approved TRAIN only",
        "gold_labels_regenerated": False,
        "external_model_calls": False,
        "dev_used_for_training": False,
        "tokenizer_source": str(tokenizer_source.relative_to(ROOT) if isinstance(tokenizer_source, Path) and tokenizer_source.is_relative_to(ROOT) else tokenizer_source),
        "tokenizer_class": type(tokenizer).__name__,
    }
    dump(OUT / "repair_source_manifest.json", source_manifest)
    dump(OUT / "repair_mining_report.json", mining_report)
    dump(OUT / "repair_length_report.json", length_report)
    readme = """# Curator Repair V1 Dataset

Deterministic, TRAIN-only targeted repair data for continual fine-tuning of the verified IT85 checkpoint-22 adapter.

- Exactly 160 unique exposures; no replay was required.
- Gold targets are copied unchanged from `curator_train_v2_it85`.
- DEV, manual-review, rejected, suspicious, and failed PhoWhisper records are excluded by hard audit.
- Token mix and length use the real Qwen2.5 tokenizer/chat template and supervised assistant tokens.
"""
    (OUT / "README.md").write_text(readme, encoding="utf-8")
    outputs = [
        OUT / "repair_train.jsonl", OUT / "repair_train_sft.jsonl", OUT / "repair_source_manifest.json",
        OUT / "repair_mining_report.json", OUT / "repair_length_report.json", OUT / "README.md",
    ]
    hashes = {path.name: sha256(path) for path in outputs}
    dump(OUT / "repair_hashes.json", hashes)
    print(json.dumps({
        "ready": True,
        "unique_original_examples": len(canonical_rows),
        "total_exposures": len(canonical_rows),
        "bucket_rows": dict(bucket_rows),
        "bucket_tokens": dict(bucket_tokens),
        "bucket_percentages": percentages,
        "max_serialized_tokens": length_report["max_serialized_tokens"],
        "hard_fail_counts": hard,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
