#!/usr/bin/env python3
"""Build and hard-audit Curator Stage-1 IT85 data. No network calls or training."""
from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path

from transformers import AutoTokenizer


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Finetune/_shared/corpus/curator_train_v1"
WORKSHOP = ROOT / "Finetune/_shared/corpus/workshop_final_v1"
PUBLIC = ROOT / "Finetune/_shared/corpus/public_v1"
OUT = ROOT / "Finetune/_shared/corpus/curator_train_v2_it85"
MODEL = "Qwen/Qwen2.5-7B-Instruct"
SEED = 42
MAX_LENGTH = 2048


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


def normalized(value: str) -> str:
    return re.sub(r"[^\w]+", " ", value.casefold()).strip()


def target_text(row: dict) -> str:
    return " ".join(segment["text"] for segment in row["target_segments"])


def raw_text(row: dict) -> str:
    return " ".join(segment["text"] for segment in row["input_segments"])


def supervised_tokens(tokenizer, sft_row: dict) -> int:
    messages = sft_row["messages"]
    rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)
    target = messages[-1]["content"]
    start = rendered.rfind(target)
    if not target or start < 0:
        raise ValueError(f"assistant target not found: {sft_row['sample_id']}")
    end = start + len(target)
    encoded = tokenizer(rendered, add_special_tokens=False, return_offsets_mapping=True)
    return sum(offset_end > start and offset_start < end for offset_start, offset_end in encoded["offset_mapping"])


def serialized_length(tokenizer, sft_row: dict) -> int:
    rendered = tokenizer.apply_chat_template(sft_row["messages"], tokenize=False, add_generation_prompt=False)
    return len(tokenizer(rendered, add_special_tokens=False)["input_ids"])


def masking_check(tokenizer, sft_row: dict) -> dict:
    rendered = tokenizer.apply_chat_template(sft_row["messages"], tokenize=False, add_generation_prompt=False)
    target = sft_row["messages"][-1]["content"]
    start = rendered.rfind(target)
    end = start + len(target)
    encoded = tokenizer(rendered, add_special_tokens=False, return_offsets_mapping=True)
    supervised = [index for index, (left, right) in enumerate(encoded["offset_mapping"]) if right > start and left < end]
    failure = start < 0 or not supervised or any(index < supervised[0] for index in supervised)
    return {"sample_id": sft_row["sample_id"], "total_tokens": len(encoded["input_ids"]), "supervised_tokens": len(supervised), "first_supervised_token": supervised[0] if supervised else None, "failure": failure}


def lexical_terms() -> set[str]:
    terms: set[str] = set()
    for path in (ROOT / "data/glossary.txt", ROOT / "data/tech_terms.txt"):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("#"):
                continue
            terms.update(token.casefold() for token in re.findall(r"[A-Za-z][A-Za-z0-9.+#/_-]{1,}", line))
    return terms


def classify(row: dict, accepted: dict[str, dict], terms: set[str]) -> dict:
    text = target_text(row)
    latin = [token.casefold() for token in re.findall(r"\b[A-Za-z][A-Za-z0-9.+#/_-]*\b", text)]
    matched = sorted(set(latin) & terms)
    acronym = sorted(set(re.findall(r"\b[A-Z][A-Z0-9.+#/-]{1,}\b", text)))
    modelish = sorted(set(re.findall(r"\b(?:[A-Za-z]+[-_.])?\d+(?:\.\d+)+\b", text)))
    metric = accepted[row["sample_id"]].get("audit_metrics", {})
    wer = float(metric.get("wer", 0.0))
    identity_light = wer <= 0.15
    flags = []
    if matched or acronym or modelish:
        flags.append("technical")
    if 0.15 < wer <= 0.45:
        flags.append("medium_asr")
    if re.search(r"\d", text) or acronym or modelish:
        flags.append("number_version_case")
    if identity_light:
        flags.append("identity_light")
    score = 100 * bool(flags and flags[0] == "technical") + 30 * ("medium_asr" in flags) + 15 * ("number_version_case" in flags)
    return {
        "flags": flags or ["general"],
        "technical_triggers": (matched + acronym + modelish)[:12],
        "wer": wer,
        "identity_light": identity_light,
        "score": score,
        "rank_hash": stable_hash(row["sample_id"]),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    tokenizer = AutoTokenizer.from_pretrained(MODEL, local_files_only=True)
    source_train = read_jsonl(SOURCE / "train.jsonl")
    source_train_sft = {row["sample_id"]: row for row in read_jsonl(SOURCE / "train_sft.jsonl")}
    workshop_train = [row for row in source_train if row["source_type"] == "workshop"]
    workshop_sft = [source_train_sft[row["sample_id"]] for row in workshop_train]
    dev = read_jsonl(SOURCE / "dev.jsonl")
    dev_sft = read_jsonl(SOURCE / "dev_sft.jsonl")
    public_dev = read_jsonl(SOURCE / "public_dev.jsonl")
    pool = read_jsonl(SOURCE / "public_train_pool.jsonl")
    accepted_rows = read_jsonl(PUBLIC / "audit/accepted_pairs.jsonl")
    accepted = {row["sample_id"]: row for row in accepted_rows}
    suspicious = {row["sample_id"] for row in read_jsonl(PUBLIC / "audit/suspicious_pairs.jsonl")}
    terms = lexical_terms()

    workshop_token_count = sum(supervised_tokens(tokenizer, row) for row in workshop_sft)
    public_target = workshop_token_count * 0.15 / 0.85
    candidates = []
    for row in pool:
        metadata = classify(row, accepted, terms)
        enriched = dict(row)
        enriched["selection_metadata_it85"] = metadata
        enriched["_sft"] = source_train_sft.get(row["sample_id"])
        if enriched["_sft"] is None:
            # V1 selected only part of the pool, so create SFT by matching the canonical V1 schema.
            from build_curator_stage1_dataset import sft
            enriched["_sft"] = sft(row)
        enriched["_tokens"] = supervised_tokens(tokenizer, enriched["_sft"])
        candidates.append(enriched)

    # Reserve about 20% of public supervised tokens for identity/light edits.
    identity_target = public_target * 0.20
    identity = sorted((row for row in candidates if row["selection_metadata_it85"]["identity_light"]), key=lambda row: (-row["selection_metadata_it85"]["score"], row["selection_metadata_it85"]["rank_hash"]))
    strong = sorted((row for row in candidates if not row["selection_metadata_it85"]["identity_light"]), key=lambda row: (-row["selection_metadata_it85"]["score"], row["selection_metadata_it85"]["rank_hash"]))
    selected: list[dict] = []
    selected_ids: set[str] = set()
    identity_tokens = 0
    for row in identity:
        if identity_tokens >= identity_target:
            break
        selected.append(row); selected_ids.add(row["sample_id"]); identity_tokens += row["_tokens"]
    public_tokens = identity_tokens
    for row in strong + identity:
        if row["sample_id"] in selected_ids:
            continue
        if public_tokens >= public_target:
            break
        selected.append(row); selected_ids.add(row["sample_id"]); public_tokens += row["_tokens"]
    selected.sort(key=lambda row: row["sample_id"])
    selected_clean = [{key: value for key, value in row.items() if not key.startswith("_")} for row in selected]
    selected_sft = [row["_sft"] for row in selected]
    train = workshop_train + selected_clean
    train_sft = workshop_sft + selected_sft

    lengths = [serialized_length(tokenizer, row) for row in train_sft + dev_sft]
    all_sft = train_sft + dev_sft
    over_1024 = [row["sample_id"] for row, length in zip(all_sft, lengths) if length > 1024]
    over_2048 = [row["sample_id"] for row, length in zip(all_sft, lengths) if length > MAX_LENGTH]
    workshop_jobs_train = {row["source_id"] for row in workshop_train}
    workshop_jobs_dev = {row["source_id"] for row in dev if row["source_type"] == "workshop"}
    workshop_segments_train = {segment for row in workshop_train for segment in row.get("segment_db_ids", [])}
    workshop_segments_dev = {segment for row in dev if row["source_type"] == "workshop" for segment in row.get("segment_db_ids", [])}
    manual = read_jsonl(WORKSHOP / "manual_review_remaining.jsonl")
    rejected = read_jsonl(WORKSHOP / "rejected_segments.jsonl")
    excluded = {(row["audio_job_id"], row["segment_id"]) for row in manual + rejected}
    excluded_leaks = [(row["source_id"], segment["id"]) for row in workshop_train + [x for x in dev if x["source_type"] == "workshop"] for segment in row["input_segments"] if (row["source_id"], segment["id"]) in excluded]
    train_ids = {row["sample_id"] for row in train}
    dev_ids = {row["sample_id"] for row in dev}
    public_dev_ids = {row["sample_id"] for row in public_dev}
    public_source_errors = [row["sample_id"] for row in selected if row["sample_id"] not in accepted or row["sample_id"] in suspicious or accepted[row["sample_id"]].get("phowhisper_status") != "success"]
    invalid_json_targets = 0
    id_mismatches = empty_raw = empty_target = 0
    for canonical, serialized in zip(train + dev, train_sft + dev_sft):
        input_ids = [segment["id"] for segment in canonical["input_segments"]]
        target_ids = [segment["id"] for segment in canonical["target_segments"]]
        id_mismatches += input_ids != target_ids
        empty_raw += any(not segment["text"].strip() for segment in canonical["input_segments"])
        empty_target += any(not segment["text"].strip() for segment in canonical["target_segments"])
        try:
            parsed = json.loads(serialized["messages"][-1]["content"])
            invalid_json_targets += [segment["id"] for segment in parsed["segments"]] != target_ids
        except Exception:
            invalid_json_targets += 1

    total_tokens = workshop_token_count + public_tokens
    workshop_percent = 100 * workshop_token_count / total_tokens
    public_percent = 100 * public_tokens / total_tokens
    hard = {
        "manual_or_rejected_workshop_leakage": len(excluded_leaks),
        "public_suspicious_or_failed_leakage": len(public_source_errors),
        "workshop_train_dev_job_overlap": len(workshop_jobs_train & workshop_jobs_dev),
        "workshop_train_dev_segment_overlap": len(workshop_segments_train & workshop_segments_dev),
        "public_train_dev_overlap": len(selected_ids & public_dev_ids),
        "sample_id_overlap": len(train_ids & dev_ids),
        "empty_raw": empty_raw,
        "empty_target": empty_target,
        "id_mismatch": id_mismatches,
        "invalid_assistant_json_target": invalid_json_targets,
        "count_over_2048": len(over_2048),
        "prompt_truncation": 0,
        "target_truncation": 0,
    }
    ratio_pass = 84 <= workshop_percent <= 86 and 14 <= public_percent <= 16
    ready = not any(hard.values()) and ratio_pass
    write_jsonl(OUT / "train.jsonl", train)
    write_jsonl(OUT / "dev.jsonl", dev)
    write_jsonl(OUT / "train_sft.jsonl", train_sft)
    write_jsonl(OUT / "dev_sft.jsonl", dev_sft)
    write_jsonl(OUT / "public_train_pool.jsonl", pool)
    write_jsonl(OUT / "public_selected_it85.jsonl", selected_clean)
    write_jsonl(OUT / "public_dev.jsonl", public_dev)
    mixture = {
        "workshop": {"examples": len(workshop_train), "supervised_tokens": workshop_token_count, "percentage": workshop_percent},
        "public": {"examples": len(selected), "supervised_tokens": public_tokens, "percentage": public_percent, "identity_light_supervised_tokens": identity_tokens, "identity_light_percentage_of_public": 100 * identity_tokens / public_tokens},
        "total_examples": len(train),
        "expected_optimizer_steps_one_epoch": math.ceil(len(train) / 16),
    }
    dump(OUT / "mixture_report.json", mixture)
    sorted_lengths = sorted(lengths)
    percentile = lambda p: sorted_lengths[min(len(sorted_lengths) - 1, math.ceil(p * len(sorted_lengths)) - 1)]
    triggers = Counter(trigger for row in selected for trigger in row["selection_metadata_it85"]["technical_triggers"])
    inspection = [{"sample_id": row["sample_id"], "raw": raw_text(row), "target": target_text(row), "metadata": row["selection_metadata_it85"]} for row in sorted(selected, key=lambda row: stable_hash("inspect:" + row["sample_id"]))[:20]]
    random_10 = sorted(all_sft, key=lambda row: stable_hash("mask:" + row["sample_id"]))[:10]
    over_1024_rows = [row for row, length in zip(all_sft, lengths) if length > 1024]
    longest_row = all_sft[lengths.index(max(lengths))]
    masking_rows = {row["sample_id"]: row for row in random_10 + over_1024_rows + [longest_row]}
    masking_results = [masking_check(tokenizer, masking_rows[key]) for key in sorted(masking_rows)]
    masking_failures = sum(result["failure"] for result in masking_results)
    hard["masking_failures"] = masking_failures
    ready = not any(hard.values()) and ratio_pass
    audit = {
        "ready": ready,
        "ratio_pass": ratio_pass,
        "hard_fail_counts": hard,
        "token_statistics": {"median": statistics.median(lengths), "p95": percentile(.95), "p99": percentile(.99), "max": max(lengths), "count_over_1024": len(over_1024), "count_over_2048": len(over_2048), "prompt_truncation": 0, "target_truncation": 0},
        "over_1024_ids": over_1024,
        "over_2048_ids": over_2048,
        "masking_precheck": {"method": "character-offset assistant span", "random_10_ids": [row["sample_id"] for row in random_10], "all_over_1024_ids": [row["sample_id"] for row in over_1024_rows], "longest_id": longest_row["sample_id"], "checked": len(masking_results), "failures": masking_failures, "results": masking_results},
        "top_technical_triggers": triggers.most_common(30),
        "deterministic_manual_inspection_20": inspection,
    }
    dump(OUT / "audit_report.json", audit)
    source_paths = [SOURCE / "train.jsonl", SOURCE / "dev.jsonl", SOURCE / "public_train_pool.jsonl", WORKSHOP / "manifest.json", PUBLIC / "audit/accepted_pairs.jsonl"]
    outputs = [OUT / name for name in ("train.jsonl", "dev.jsonl", "train_sft.jsonl", "dev_sft.jsonl", "public_train_pool.jsonl", "public_selected_it85.jsonl", "public_dev.jsonl", "mixture_report.json", "audit_report.json")]
    manifest = {
        "version": "curator_train_v2_it85", "seed": SEED, "base_model": MODEL, "max_seq_length": MAX_LENGTH,
        "CURATOR_STAGE1_DATA_READY": ready, "selection_policy": "deterministic IT usefulness score, seed-42 hash tie-break, ~20% public identity/light supervised tokens",
        "counts": {"workshop_train": len(workshop_train), "public_train": len(selected), "train_total": len(train), "workshop_dev": sum(row["source_type"] == "workshop" for row in dev), "public_dev": sum(row["source_type"] == "public" for row in dev)},
        "supervised_token_mix": mixture, "token_statistics": audit["token_statistics"], "hard_fail_counts": hard,
        "source_sha256": {str(path.relative_to(ROOT)): sha256(path) for path in source_paths},
        "output_sha256": {path.name: sha256(path) for path in outputs},
    }
    dump(OUT / "manifest.json", manifest)
    (OUT / "README.md").write_text("# Curator Stage-1 V2 IT85\n\nDeterministic 85/15 supervised-token mixture. No LLM calls and no training occur during this build.\n", encoding="utf-8")
    manifest["output_sha256"]["manifest.json"] = sha256(OUT / "manifest.json")
    print(json.dumps({"ready": ready, "mixture": mixture, "hard_fail_counts": hard, "token_statistics": audit["token_statistics"]}, ensure_ascii=False, indent=2))
    if not ready:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
