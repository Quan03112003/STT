#!/usr/bin/env python3
"""Run the production FactExtractor against the frozen closed-world Golden dataset."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment
from sentence_transformers import SentenceTransformer

from src.agents.formatting import Block, Segment
from src.agents.nodes.fact_extractor import extract_facts
from src.config import get_settings

FACT_TYPES = ("decision", "commitment", "risk", "open_question", "info")
MATCHER_CONFIG = {
    "name": "multilingual_minilm_hungarian_v1",
    "embedding_model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    "weights": {
        "semantic": 0.70,
        "evidence": 0.15,
        "type": 0.06,
        "owner": 0.04,
        "due_date": 0.03,
        "numbers": 0.02,
    },
    "minimum_assignment_score": 0.60,
    "semantic_only_floor": 0.70,
    "semantic_with_evidence_floor": 0.52,
    "policy": "fixed before inference; never calibrated on this Golden",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_commit() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _append(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            rows.append(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
    return rows


def _norm(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.findall(r"[\w./%-]+", text, flags=re.UNICODE))


def _numbers(value: str | None) -> tuple[str, ...]:
    return tuple(sorted(re.findall(r"(?<!\w)[+-]?\d+(?:[.,]\d+)?%?", value or "")))


def _set_f1(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    overlap = len(left & right)
    return 2.0 * overlap / (len(left) + len(right))


def _attr_equal(predicted: str | None, expected: str | None) -> float:
    return float(_norm(predicted) == _norm(expected))


def _number_equal(predicted: dict[str, Any], golden: dict[str, Any]) -> float:
    p = _numbers(predicted.get("content"))
    g = _numbers(golden.get("content"))
    return 1.0 if not g else float(p == g)


def _segments_from_case(case: dict[str, Any]) -> tuple[list[Segment], list[Block]]:
    segments: list[Segment] = []
    for source_block in case["blocks"]:
        for item in source_block["segments"]:
            segments.append(
                Segment(
                    id=item["id"],
                    start_ms=int(item["start_ms"]),
                    end_ms=int(item["end_ms"]),
                    text_raw=item.get("text_raw", ""),
                    text_cleaned=item.get("text_cleaned", ""),
                    speaker_label=item.get("speaker_label"),
                    speaker_user_id=item.get("speaker_user_id"),
                    block_id="",
                    confidence=item.get("confidence"),
                    text_cleaned_by=item.get("text_cleaned_by"),
                )
            )

    block_ms = 450_000
    grouped: dict[int, list[Segment]] = defaultdict(list)
    for segment in segments:
        grouped[segment.start_ms // block_ms].append(segment)
    blocks: list[Block] = []
    duration_ms = round(float(case.get("total_duration_sec", 0)) * 1000)
    for position, index in enumerate(sorted(grouped), 1):
        members = grouped[index]
        block_id = f"B{position}"
        for segment in members:
            segment.block_id = block_id
        blocks.append(
            Block(
                id=block_id,
                header=f"production fixed window {position}",
                start_ms=index * block_ms,
                end_ms=min((index + 1) * block_ms, duration_ms) if duration_ms else (index + 1) * block_ms,
                segments=members,
            )
        )
    return segments, blocks


def _gold_facts(case: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    for row in case["gold_facts"]:
        fact = dict(row["fact"])
        fact["gold_fact_id"] = row["gold_fact_id"]
        fact["evaluation"] = row.get("evaluation", {})
        output.append(fact)
    return output


async def _infer(case: dict[str, Any]) -> dict[str, Any]:
    segments, blocks = _segments_from_case(case)
    started = time.perf_counter()
    facts, warnings = await extract_facts(segments, blocks)
    return {
        "meeting_id": case["meeting_id"],
        "split": case["evaluation"]["split"],
        "status": "ok",
        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
        "warnings": warnings,
        "predicted_facts": [fact.model_dump(mode="json") for fact in facts],
    }


def _match_meeting(
    model: SentenceTransformer,
    meeting_id: str,
    split: str,
    predicted: list[dict[str, Any]],
    golden: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not predicted or not golden:
        matches: list[dict[str, Any]] = []
    else:
        texts = [fact["content"] for fact in predicted] + [fact["content"] for fact in golden]
        embeddings = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        p_emb = np.asarray(embeddings[: len(predicted)])
        g_emb = np.asarray(embeddings[len(predicted) :])
        semantic = p_emb @ g_emb.T
        scores = np.zeros_like(semantic)
        details: dict[tuple[int, int], dict[str, float]] = {}
        for p_idx, pred in enumerate(predicted):
            pred_evidence = {item["segment_id"] for item in pred.get("evidence", [])}
            for g_idx, gold in enumerate(golden):
                gold_evidence = {item["segment_id"] for item in gold.get("evidence", [])}
                signals = {
                    "semantic_similarity": float(semantic[p_idx, g_idx]),
                    "evidence_overlap_f1": _set_f1(pred_evidence, gold_evidence),
                    "type_compatible": float(pred.get("type") == gold.get("type")),
                    "owner_equal": _attr_equal(pred.get("owner_name"), gold.get("owner_name")),
                    "due_date_equal": _attr_equal(pred.get("due_date"), gold.get("due_date")),
                    "numbers_equal": _number_equal(pred, gold),
                }
                score = sum(
                    MATCHER_CONFIG["weights"][name] * value
                    for name, value in (
                        ("semantic", signals["semantic_similarity"]),
                        ("evidence", signals["evidence_overlap_f1"]),
                        ("type", signals["type_compatible"]),
                        ("owner", signals["owner_equal"]),
                        ("due_date", signals["due_date_equal"]),
                        ("numbers", signals["numbers_equal"]),
                    )
                )
                scores[p_idx, g_idx] = score
                signals["assignment_score"] = float(score)
                details[p_idx, g_idx] = signals
        pred_indices, gold_indices = linear_sum_assignment(-scores)
        matches = []
        for p_idx, g_idx in zip(pred_indices.tolist(), gold_indices.tolist(), strict=True):
            signals = details[p_idx, g_idx]
            semantic_ok = signals["semantic_similarity"] >= MATCHER_CONFIG["semantic_only_floor"]
            grounded_ok = (
                signals["semantic_similarity"] >= MATCHER_CONFIG["semantic_with_evidence_floor"]
                and signals["evidence_overlap_f1"] > 0.0
            )
            if signals["assignment_score"] < MATCHER_CONFIG["minimum_assignment_score"]:
                continue
            if not (semantic_ok or grounded_ok):
                continue
            matches.append(
                {
                    "meeting_id": meeting_id,
                    "split": split,
                    "prediction_index": p_idx,
                    "gold_fact_id": golden[g_idx]["gold_fact_id"],
                    "predicted": predicted[p_idx],
                    "gold": golden[g_idx],
                    "signals": signals,
                }
            )

    matched_pred = {row["prediction_index"] for row in matches}
    matched_gold = {row["gold_fact_id"] for row in matches}
    failures: list[dict[str, Any]] = []
    for index, fact in enumerate(predicted):
        if index not in matched_pred:
            failures.append({"meeting_id": meeting_id, "split": split, "label": "hallucinated_fact", "predicted": fact})
    for fact in golden:
        if fact["gold_fact_id"] not in matched_gold:
            failures.append({"meeting_id": meeting_id, "split": split, "label": "missed_fact", "gold": fact})
    for match in matches:
        pred, gold, signals = match["predicted"], match["gold"], match["signals"]
        if pred.get("type") != gold.get("type"):
            failures.append({"meeting_id": meeting_id, "split": split, "label": "wrong_type", "match": match})
        if gold.get("owner_name") and not signals["owner_equal"]:
            failures.append({"meeting_id": meeting_id, "split": split, "label": "wrong_owner", "match": match})
        if gold.get("due_date") and not signals["due_date_equal"]:
            failures.append({"meeting_id": meeting_id, "split": split, "label": "wrong_due_date", "match": match})
        if _numbers(gold.get("content")) and not signals["numbers_equal"]:
            failures.append({"meeting_id": meeting_id, "split": split, "label": "wrong_number", "match": match})
        if not signals["evidence_overlap_f1"]:
            failures.append({"meeting_id": meeting_id, "split": split, "label": "unsupported_evidence", "match": match})
        elif signals["evidence_overlap_f1"] < 1.0:
            failures.append({"meeting_id": meeting_id, "split": split, "label": "evidence_wrong_segment", "match": match})
    return matches, failures


def _safe_div(numerator: int | float, denominator: int | float) -> float:
    return float(numerator / denominator) if denominator else 0.0


def _metrics(
    cases: list[dict[str, Any]],
    predictions: dict[str, dict[str, Any]],
    matches: list[dict[str, Any]],
) -> dict[str, Any]:
    total_gold = sum(len(case["gold_facts"]) for case in cases)
    total_pred = sum(len(predictions[case["meeting_id"]].get("predicted_facts", [])) for case in cases)
    matched = len(matches)
    precision = _safe_div(matched, total_pred)
    recall = _safe_div(matched, total_gold)
    f1 = _safe_div(2 * precision * recall, precision + recall)
    by_type: dict[str, dict[str, float | int]] = {}
    all_gold_types = Counter(
        row["fact"]["type"] for case in cases for row in case["gold_facts"]
    )
    all_pred_types = Counter(
        fact["type"]
        for case in cases
        for fact in predictions[case["meeting_id"]].get("predicted_facts", [])
    )
    correct_types = Counter(
        row["gold"]["type"]
        for row in matches
        if row["predicted"]["type"] == row["gold"]["type"]
    )
    for fact_type in FACT_TYPES:
        p = _safe_div(correct_types[fact_type], all_pred_types[fact_type])
        r = _safe_div(correct_types[fact_type], all_gold_types[fact_type])
        by_type[fact_type] = {
            "support": all_gold_types[fact_type],
            "predicted": all_pred_types[fact_type],
            "precision": p,
            "recall": r,
            "f1": _safe_div(2 * p * r, p + r),
        }
    owner_rows = [row for row in matches if row["gold"].get("owner_name")]
    due_rows = [row for row in matches if row["gold"].get("due_date")]
    number_rows = [row for row in matches if _numbers(row["gold"].get("content"))]
    evidence_rows = [row for row in matches if row["gold"].get("evidence")]
    type_macro = sum(float(by_type[t]["f1"]) for t in FACT_TYPES) / len(FACT_TYPES)
    return {
        "schema_version": "fact_extractor_benchmark_metrics_v1",
        "meetings": len(cases),
        "gold_facts": total_gold,
        "predicted_facts": total_pred,
        "matched_facts": matched,
        "fact_precision": precision,
        "fact_recall": recall,
        "fact_f1": f1,
        "type_macro_f1": type_macro,
        "by_type": by_type,
        "hallucination_rate": _safe_div(total_pred - matched, total_pred),
        "missed_fact_rate": _safe_div(total_gold - matched, total_gold),
        "owner_accuracy": _safe_div(sum(row["signals"]["owner_equal"] for row in owner_rows), len(owner_rows)) if owner_rows else None,
        "owner_accuracy_support": len(owner_rows),
        "due_date_accuracy": _safe_div(sum(row["signals"]["due_date_equal"] for row in due_rows), len(due_rows)) if due_rows else None,
        "due_date_accuracy_support": len(due_rows),
        "number_accuracy": _safe_div(sum(row["signals"]["numbers_equal"] for row in number_rows), len(number_rows)) if number_rows else None,
        "number_accuracy_support": len(number_rows),
        "evidence_grounding_accuracy": _safe_div(sum(row["signals"]["evidence_overlap_f1"] > 0 for row in evidence_rows), len(evidence_rows)) if evidence_rows else None,
        "evidence_grounding_support": len(evidence_rows),
    }


async def main_async(args: argparse.Namespace) -> int:
    cases = _load_jsonl(args.golden)
    if args.max_meetings:
        cases = cases[: args.max_meetings]
    args.results.mkdir(parents=True, exist_ok=True)
    predictions_path = args.results / "predictions.jsonl"
    existing = {
        row["meeting_id"]: row
        for row in _load_jsonl(predictions_path)
        if predictions_path.exists() and row.get("status") == "ok"
    } if predictions_path.exists() else {}
    settings = get_settings()
    manifest = {
        "schema_version": "fact_extractor_benchmark_run_v1",
        "golden_path": str(args.golden),
        "golden_sha256": _sha256(args.golden),
        "git_commit": _git_commit(),
        "production_provider": settings.llm_provider,
        "production_model": settings.model_name,
        "block_minutes": 7.5,
        "matcher": MATCHER_CONFIG,
        "strict_human_only_taxonomy": False,
    }
    manifest_path = args.results / "manifest.json"
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
        raise RuntimeError("manifest mismatch; use a new results directory")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for index, case in enumerate(cases, 1):
        meeting_id = case["meeting_id"]
        if meeting_id in existing:
            continue
        print(f"FactExtractor {index}/{len(cases)}: {meeting_id}", flush=True)
        try:
            row = await _infer(case)
        except Exception as exc:
            row = {"meeting_id": meeting_id, "split": case["evaluation"]["split"], "status": "error", "error_type": type(exc).__name__, "error": str(exc), "predicted_facts": []}
        _append(predictions_path, row)
        existing[meeting_id] = row

    errors = [row for row in existing.values() if row.get("status") != "ok"]
    if errors:
        (args.results / "metrics.json").write_text(
            json.dumps({"status": "INCOMPLETE", "errors": errors}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return 1

    model = SentenceTransformer(MATCHER_CONFIG["embedding_model"], local_files_only=True)
    all_matches: list[dict[str, Any]] = []
    all_failures: list[dict[str, Any]] = []
    for case in cases:
        meeting_id = case["meeting_id"]
        matched, failed = _match_meeting(
            model,
            meeting_id,
            case["evaluation"]["split"],
            existing[meeting_id]["predicted_facts"],
            _gold_facts(case),
        )
        all_matches.extend(matched)
        all_failures.extend(failed)
    for name, rows in (("matches.jsonl", all_matches), ("failures.jsonl", all_failures)):
        path = args.results / name
        path.write_text("".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in rows), encoding="utf-8")
    metrics = _metrics(cases, existing, all_matches)
    metrics["failure_counts"] = dict(Counter(row["label"] for row in all_failures))
    (args.results / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--golden", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--max-meetings", type=int)
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
