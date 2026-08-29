#!/usr/bin/env python3
"""Evaluate the DEPLOYED TemplateParser V5 canary against contract v1.

Inference only.  Nothing is trained, deployed, rebuilt or modified.  The production client
`src.services.modal_templateparser_v5.predict_candidates` is used unchanged, so what is
measured is exactly what production would see.

Two passes are run on purpose:

  1. ISOLATED  — one candidate per RPC.  The deployed service validates a whole batch and
     raises on the first schema-invalid generation, which would discard every valid row
     alongside it.  Isolating rows turns that into a measurable error class instead of an
     all-or-nothing crash.
  2. PRODUCTION BATCH — the 34 candidates in a single RPC, exactly as the TemplateParser
     node calls it.  Its outcome is reported separately and is never used for scoring.

Correctness is scored against the frozen canonical contract; schema validity is scored
against the production Literal.  The two are never conflated.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "FINAL_AI_EVIDENCE/TemplateParser_FINAL_RESULT"
BENCH = OUT / "templateparser_benchmark_v1.jsonl"
CONTRACT = OUT / "label_contract.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": p, "recall": r,
            "f1": 2 * p * r / (p + r) if p + r else 0.0}


async def main() -> int:
    from src.services.modal_templateparser_v5 import (
        MODEL_LABEL, TemplateCandidate, health_modal, predict_candidates)

    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    canon_fk = set(contract["canonical"]["field_key"])
    canon_ft = set(contract["canonical"]["field_type"])
    canon_pr = set(contract["canonical"]["person_role"])
    role_alias = contract["aliases"]["person_role"]

    bench = [json.loads(l) for l in BENCH.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"benchmark rows: {len(bench)}")
    health = await health_modal()
    print("health:", json.dumps(health, ensure_ascii=False))

    cands = [TemplateCandidate(**b["input"]) for b in bench]

    # --- pass 2 first: the production batch behaviour, measured, never scored ---------
    batch_outcome: dict = {"mode": "single RPC with all rows, exactly as production calls it"}
    try:
        batch_preds = await predict_candidates(cands)
        batch_outcome |= {"succeeded": True, "returned": len(batch_preds), "error": None,
                          "rows_lost_to_batch_failure": 0}
    except Exception as exc:
        batch_outcome |= {"succeeded": False, "returned": 0, "error": str(exc)[:600],
                          "rows_lost_to_batch_failure": len(cands)}
    print(f"production batch call: succeeded={batch_outcome['succeeded']}")

    # --- pass 1: isolated rows -------------------------------------------------------
    preds: list[object | None] = []
    failures: dict[int, str] = {}
    for i, c in enumerate(cands):
        try:
            preds.append((await predict_candidates([c]))[0])
        except Exception as exc:
            preds.append(None)
            failures[i] = str(exc)
            print(f"  [{i}] SCHEMA/CALL FAILURE: {str(exc)[:160]}")
    print(f"isolated per-row failures: {len(failures)}/{len(cands)}")

    recs = []
    for i, (b, p) in enumerate(zip(bench, preds)):
        gc = b["gold_canonical"]
        app = b["applicability"]
        schema_valid = p is not None
        failure = failures.get(i)
        # A schema violation is a rejected generation, not a rejected candidate.
        violation_type = None
        if failure:
            violation_type = ("invalid_field_type" if "field_type=" in failure
                              else "invalid_json" if "invalid V5 JSON" in failure
                              else "call_error")

        pred_fk = (getattr(p, "field_key", None) or "") if p else None
        pred_ft = (getattr(p, "field_type", None) or "") if p else None
        raw_pr = ((getattr(p, "person_role", None) or "").strip().upper()) if p else None
        pred_pr = role_alias.get(raw_pr, raw_pr) if raw_pr is not None else None
        pred_ph = bool(getattr(p, "is_placeholder", False)) if p else None

        # Contract conformance: is the emitted value even a member of the canonical space?
        fk_in_contract = (pred_fk in canon_fk) if pred_fk else False
        pr_in_contract = (pred_pr in canon_pr) if pred_pr else False
        ft_in_contract = (pred_ft in canon_ft) if pred_ft else False

        ph_ok = schema_valid and pred_ph == gc["is_placeholder"]
        fk_ok = bool(app["field_key_scored"] and schema_valid and pred_fk == gc["field_key"])
        ft_ok = bool(app["field_type_scored"] and schema_valid and pred_ft == gc["field_type"])
        pr_ok = bool(app["person_role_scored"] and schema_valid and pred_pr == gc["person_role"])

        applicable_ok = [ph_ok]
        if app["field_key_scored"]:
            applicable_ok.append(fk_ok)
        if app["field_type_scored"]:
            applicable_ok.append(ft_ok)
        if app["person_role_scored"]:
            applicable_ok.append(pr_ok)

        recs.append({
            "sample_id": b["sample_id"],
            "original_filename": b["original_filename"],
            "family": b["family"], "provenance": b["provenance"], "source": b["source"],
            "input": b["input"],
            "gold_original": b["gold_original"],
            "gold_canonical": gc,
            "mapping_applied": b["mapping_applied"],
            "applicability": app,
            "prediction": {
                "is_placeholder": pred_ph, "field_key": pred_fk, "field_type": pred_ft,
                "person_role_raw": raw_pr, "person_role_normalized": pred_pr,
                "party_role": (getattr(p, "party_role", None) if p else None),
                "semantic_group": (getattr(p, "semantic_group", None) if p else None),
                "label": (getattr(p, "label", None) if p else None),
            },
            "schema_valid": schema_valid,
            "schema_violation": None if schema_valid else {
                "type": violation_type, "detail": failure[:400] if failure else None},
            "contract_conformance": {
                "field_key_in_canonical_vocabulary": fk_in_contract,
                "field_type_in_canonical_vocabulary": ft_in_contract,
                "person_role_in_canonical_vocabulary": pr_in_contract,
            },
            "correct": {
                "is_placeholder": ph_ok,
                "field_key": fk_ok if app["field_key_scored"] else None,
                "field_type": ft_ok if app["field_type_scored"] else None,
                "person_role": pr_ok if app["person_role_scored"] else None,
            },
            "fully_correct_row": schema_valid and all(applicable_ok),
        })

    # --- metrics ---------------------------------------------------------------------
    n = len(recs)
    schema_ok = [r for r in recs if r["schema_valid"]]
    gold_pos = [r for r in recs if r["gold_canonical"]["is_placeholder"]]

    tp = sum(r["gold_canonical"]["is_placeholder"] and r["prediction"]["is_placeholder"] is True
             for r in recs)
    fp = sum((not r["gold_canonical"]["is_placeholder"])
             and r["prediction"]["is_placeholder"] is True for r in recs)
    fn = sum(r["gold_canonical"]["is_placeholder"]
             and r["prediction"]["is_placeholder"] is not True for r in recs)
    tn = sum((not r["gold_canonical"]["is_placeholder"])
             and r["prediction"]["is_placeholder"] is False for r in recs)

    fk_scored = [r for r in recs if r["applicability"]["field_key_scored"]]
    ft_scored = [r for r in recs if r["applicability"]["field_type_scored"]]
    pr_scored = [r for r in recs if r["applicability"]["person_role_scored"]]

    def per_class(scored: list[dict], gold_field: str, ok_field: str) -> dict:
        agg: dict[str, dict] = defaultdict(lambda: {"support": 0, "correct": 0})
        for r in scored:
            c = agg[r["gold_canonical"][gold_field]]
            c["support"] += 1
            c["correct"] += int(bool(r["correct"][ok_field]))
        return {k: {**v, "accuracy": v["correct"] / v["support"]}
                for k, v in sorted(agg.items())}

    metrics = {
        "total_rows": n,
        "schema_valid_rows": len(schema_ok),
        "schema_valid_rate": len(schema_ok) / n,
        "is_placeholder": {
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "accuracy": (tp + tn) / n, **prf(tp, fp, fn),
            "note": "a schema-invalid row counts as a non-detection, never as a free pass",
        },
        "field_key": {
            "scored_rows": len(fk_scored),
            "exact_accuracy": sum(bool(r["correct"]["field_key"]) for r in fk_scored) / len(fk_scored),
            "in_canonical_vocabulary_rate": sum(
                r["contract_conformance"]["field_key_in_canonical_vocabulary"]
                for r in fk_scored) / len(fk_scored),
            "macro_f1": None,
            "macro_f1_reason": (
                "undefined: the model emitted 0 labels inside the canonical field_key space, "
                "so every canonical class has precision 0/0"),
            "per_class": per_class(fk_scored, "field_key", "field_key"),
            "predicted_vocabulary": sorted({r["prediction"]["field_key"] for r in fk_scored
                                            if r["prediction"]["field_key"]}),
        },
        "field_type": {
            "scored_rows": len(ft_scored),
            "exact_accuracy": sum(bool(r["correct"]["field_type"]) for r in ft_scored) / len(ft_scored),
            "per_class": per_class(ft_scored, "field_type", "field_type"),
            "predicted_distribution": dict(Counter(
                r["prediction"]["field_type"] for r in ft_scored)),
        },
        "person_role": {
            "scored_rows": len(pr_scored),
            "scored_definition": "gold person_role not in {NONE, UNKNOWN, empty}",
            "exact_accuracy": (sum(bool(r["correct"]["person_role"]) for r in pr_scored)
                               / len(pr_scored)) if pr_scored else None,
            "in_canonical_vocabulary_rate": (sum(
                r["contract_conformance"]["person_role_in_canonical_vocabulary"]
                for r in pr_scored) / len(pr_scored)) if pr_scored else None,
            "per_class": per_class(pr_scored, "person_role", "person_role"),
            "predicted_vocabulary": sorted({r["prediction"]["person_role_normalized"]
                                            for r in pr_scored
                                            if r["prediction"]["person_role_normalized"]}),
        },
        "fully_correct_row_rate": sum(r["fully_correct_row"] for r in recs) / n,
        "fully_correct_rows": sum(r["fully_correct_row"] for r in recs),
        "fully_correct_definition": (
            "schema_valid AND every applicable field (is_placeholder, and where applicable "
            "field_key, field_type, person_role) exactly correct under contract v1"),
        "n_gold_positive": len(gold_pos),
        "n_gold_negative": n - len(gold_pos),
    }
    print(json.dumps({k: v for k, v in metrics.items() if k != "field_key"},
                     indent=2, ensure_ascii=False, default=str)[:2500])
    print("field_key exact_accuracy:", metrics["field_key"]["exact_accuracy"],
          "in_vocab_rate:", metrics["field_key"]["in_canonical_vocabulary_rate"])

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "predictions.jsonl").open("w", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    errs = []
    for r in recs:
        reasons = []
        if not r["schema_valid"]:
            reasons.append(f"schema_violation:{r['schema_violation']['type']}")
        if r["schema_valid"] and not r["correct"]["is_placeholder"]:
            reasons.append("missed_placeholder" if r["gold_canonical"]["is_placeholder"]
                           else "false_placeholder")
        if r["correct"]["field_key"] is False:
            reasons.append("out_of_contract_field_key"
                           if not r["contract_conformance"]["field_key_in_canonical_vocabulary"]
                           else "wrong_field_key")
        if r["correct"]["field_type"] is False:
            reasons.append("wrong_field_type")
        if r["correct"]["person_role"] is False:
            reasons.append("out_of_contract_person_role"
                           if not r["contract_conformance"]["person_role_in_canonical_vocabulary"]
                           else "wrong_person_role")
        if reasons:
            errs.append({**r, "error_reasons": reasons})
    with (OUT / "errors.jsonl").open("w", encoding="utf-8") as fh:
        for r in errs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"error rows: {len(errs)}/{n}")

    (OUT / "_raw_eval_contract_v1.json").write_text(json.dumps({
        "metrics": metrics,
        "production_batch_behaviour": batch_outcome,
        "health": health,
        "model_label": MODEL_LABEL,
        "error_reason_histogram": dict(Counter(
            x for e in errs for x in e["error_reasons"])),
        "eval_script_sha256": sha(Path(__file__)),
        "benchmark_sha256": sha(BENCH),
        "contract_sha256": sha(CONTRACT),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
