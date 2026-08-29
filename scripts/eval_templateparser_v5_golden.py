#!/usr/bin/env python3
"""Evaluate the DEPLOYED TemplateParser Qwen V5 canary on the held-out GOLDEN split.

Inference only. Calls the existing production client `predict_candidates`, which targets
the already-deployed Modal app -- nothing is deployed, rebuilt or retrained here.
The GOLDEN rows are fed exactly as production feeds them: the four PlaceholderScanner
fields, never the pre-rendered `model_input` string.
"""
from __future__ import annotations
import asyncio, csv, hashlib, json, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PREP = Path("/Users/hunggoodboy/Documents/qwen_v5_prep_v3_web_augmented")
GOLD = PREP / "TemplateParser_Golden_V5_FINAL.csv"
OUT = ROOT / "FINAL_AI_EVIDENCE/TemplateParser_FINAL_RESULT"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


async def main() -> int:
    from src.services.modal_templateparser_v5 import (
        TemplateCandidate, predict_candidates, MODEL_LABEL, health_modal)

    rows = list(csv.DictReader(open(GOLD, encoding="utf-8")))
    print(f"GOLDEN rows: {len(rows)}")
    health = await health_modal()
    print("health:", json.dumps(health, ensure_ascii=False))

    cands = [TemplateCandidate(raw=r["raw"], context_before=r["context_before"],
                               previous_line=r["previous_line"], context_after=r["context_after"])
             for r in rows]
    # Per-candidate calls, NOT one batch. The deployed service validates the whole batch
    # and raises on the first schema-invalid generation, which would discard the 33 valid
    # rows alongside it. Scoring one row at a time turns that into a measurable error
    # class ("schema_violation") instead of an all-or-nothing crash. Production code is
    # untouched; this is the benchmark harness being stricter about attribution.
    preds, failures = [], {}
    for i, c in enumerate(cands):
        try:
            preds.append((await predict_candidates([c]))[0])
        except Exception as exc:
            preds.append(None)
            failures[i] = str(exc)
            print(f"  [{i}] SCHEMA/CALL FAILURE: {str(exc)[:160]}")
    print(f"per-row failures: {len(failures)}/{len(cands)}")

    recs = []
    for idx, (r, p) in enumerate(zip(rows, preds)):
        if p is None:
            gold_pos = r["gold_is_placeholder"].strip().lower() == "true"
            recs.append({
                "sample_id": r["fingerprint"], "original_filename": r["original_filename"],
                "family": r["family"], "provenance": r["provenance"], "source": r["source"],
                "raw": r["raw"], "context_before": r["context_before"],
                "previous_line": r["previous_line"], "context_after": r["context_after"],
                "gold_is_placeholder": gold_pos, "gold_field_key": r["gold_field_key"],
                "gold_person_role": r["person_role"], "gold_party_role": r["party_role"],
                "pred_is_placeholder": False, "pred_field_key": None, "pred_label": None,
                "pred_field_type": None, "pred_semantic_group": None,
                "pred_person_role": None, "pred_party_role": None,
                "call_failed": True, "failure": failures.get(idx)})
            continue
        gold_pos = r["gold_is_placeholder"].strip().lower() == "true"
        recs.append({
            "call_failed": False, "failure": None,
            "sample_id": r["fingerprint"], "original_filename": r["original_filename"],
            "family": r["family"], "provenance": r["provenance"], "source": r["source"],
            "raw": r["raw"], "context_before": r["context_before"],
            "previous_line": r["previous_line"], "context_after": r["context_after"],
            "gold_is_placeholder": gold_pos, "gold_field_key": r["gold_field_key"],
            "gold_person_role": r["person_role"], "gold_party_role": r["party_role"],
            "pred_is_placeholder": p.is_placeholder, "pred_field_key": p.field_key,
            "pred_label": p.label, "pred_field_type": p.field_type,
            "pred_semantic_group": p.semantic_group,
            "pred_person_role": p.person_role, "pred_party_role": p.party_role,
        })

    # --- metrics -------------------------------------------------------------
    tp = sum(r["gold_is_placeholder"] and r["pred_is_placeholder"] for r in recs)
    fp = sum((not r["gold_is_placeholder"]) and r["pred_is_placeholder"] for r in recs)
    fn = sum(r["gold_is_placeholder"] and (not r["pred_is_placeholder"]) for r in recs)
    tn = sum((not r["gold_is_placeholder"]) and (not r["pred_is_placeholder"]) for r in recs)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec_ = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec_ / (prec + rec_) if prec + rec_ else 0.0

    pos = [r for r in recs if r["gold_is_placeholder"]]
    fk_hit = [r for r in pos if (r["pred_field_key"] or "") == r["gold_field_key"]]
    # field_key is only scored where the model also accepted the candidate
    detected = [r for r in pos if r["pred_is_placeholder"]]
    fk_hit_detected = [r for r in detected if (r["pred_field_key"] or "") == r["gold_field_key"]]
    role_scored = [r for r in pos if (r["gold_person_role"] or "NONE") != "NONE"]
    role_hit = [r for r in role_scored
                if (r["pred_person_role"] or "NONE").upper() == r["gold_person_role"].upper()]
    # end-to-end: accepted AND field_key exactly right
    e2e = len(fk_hit) / len(pos) if pos else 0.0

    per_class = defaultdict(lambda: {"support": 0, "correct": 0, "detected": 0})
    for r in pos:
        c = per_class[r["gold_field_key"]]
        c["support"] += 1
        c["detected"] += int(r["pred_is_placeholder"])
        c["correct"] += int((r["pred_field_key"] or "") == r["gold_field_key"])
    per_class = {k: {**v, "recall": v["correct"] / v["support"]}
                 for k, v in sorted(per_class.items())}

    metrics = {
        "n_rows": len(recs), "n_positive": len(pos), "n_negative": len(recs) - len(pos),
        "placeholder_detection": {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                                  "precision": prec, "recall": rec_, "f1": f1,
                                  "accuracy": (tp + tn) / len(recs)},
        "field_key_exact_match_end_to_end": e2e,
        "field_key_exact_match_given_detected": (
            len(fk_hit_detected) / len(detected) if detected else None),
        "person_role_accuracy": (len(role_hit) / len(role_scored) if role_scored else None),
        "person_role_scored_n": len(role_scored),
        "unique_gold_field_keys": len(per_class),
        "schema_violation_or_call_failures": sum(1 for r in recs if r["call_failed"]),
    }
    print(json.dumps(metrics, indent=2, ensure_ascii=False))

    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "predictions.jsonl", "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    errs = [r for r in recs
            if r["gold_is_placeholder"] != r["pred_is_placeholder"]
            or (r["gold_is_placeholder"] and (r["pred_field_key"] or "") != r["gold_field_key"])]
    with open(OUT / "errors.jsonl", "w", encoding="utf-8") as f:
        for r in errs:
            r = dict(r)
            r["error_type"] = ("missed_placeholder" if r["gold_is_placeholder"]
                               and not r["pred_is_placeholder"]
                               else "false_placeholder" if not r["gold_is_placeholder"]
                               else "wrong_field_key")
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"errors: {len(errs)}")
    json.dump({"metrics": metrics, "per_class": per_class, "health": health,
               "model_label": MODEL_LABEL, "gold_sha256": sha(GOLD),
               "created_at": datetime.now(timezone.utc).isoformat()},
              open(OUT / "_raw_eval.json", "w", encoding="utf-8"),
              indent=2, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
