#!/usr/bin/env python3
"""The benchmark that actually matters: Routed-DeepSeek vs DeepSeek-All vs RAW.

Need-Curator precision/recall answers "does the classifier agree with its labels". This
answers the production question: if the Risk Assessor picks which segments go to DeepSeek,
is the resulting transcript better than sending everything, and better than sending nothing?

Scored with the SAME frozen evaluator every Curator benchmark in this repo uses, so the
numbers are comparable with the Government routing benchmark.

Three systems over the dev split's workshop segments:
  RAW             keep every PhoWhisper output
  DEEPSEEK_ALL    send every segment to DeepSeek (today's production behaviour)
  ROUTED          send only segments the Risk Assessor flags, keep RAW for the rest

ORACLE and CONFIDENCE baselines are included as bounds: a router cannot be called useful
until it beats the trivial one, and cannot be called finished until it approaches the oracle.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import router_eval_core as EV  # noqa: E402
from risk_metrics import similarity  # noqa: E402

DEV = ROOT / "Finetune/curator_finetune/data/risk_assessor_v2_1/dev.jsonl"


def jl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def score(rows: list[dict[str, Any]], texts: list[str]) -> dict[str, Any]:
    golds = [r["gold_text"] for r in rows]
    exact = sum(1 for g, t in zip(golds, texts) if EV.norm_text(g) == EV.norm_text(t))
    return {
        "n": len(rows),
        "wer": round(EV.rate(golds, texts), 6),
        "cer": round(EV.rate(golds, texts, chars=True), 6),
        "similarity": round(sum(similarity(t, g) for g, t in zip(golds, texts)) / max(1, len(rows)), 6),
        "exact_match": round(exact / max(1, len(rows)), 4),
    }


def system(rows, route_flags) -> list[str]:
    return [(r["deepseek_cleaned"] or r["text_raw"]) if f else r["text_raw"]
            for r, f in zip(rows, route_flags)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dev", type=Path, default=DEV)
    ap.add_argument("--predictions", type=Path, default=None,
                    help="JSONL of {record_id, need_curator_prob} from the trained model")
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args()

    rows = [r for r in jl(a.dev)
            if r["dataset"] == "workshop" and r["deepseek_cleaned"]]
    print(f"dev workshop segments with a DeepSeek output: {len(rows)}")
    print(f"audio jobs: {sorted({r['audio_job_id'][:8] for r in rows})}\n")

    systems: dict[str, list[bool]] = {
        "RAW": [False] * len(rows),
        "DEEPSEEK_ALL": [True] * len(rows),
        # Upper bound: route exactly when DeepSeek is genuinely closer to GOLD. No model can
        # beat this, so it says how much headroom routing has at all.
        "ORACLE": [(r["metrics"]["deepseek_gain_wer"] > 0
                    or (r["metrics"]["deepseek_gain_wer"] == 0
                        and r["metrics"]["deepseek_gain_similarity"] > 0)) for r in rows],
        # Trivial baseline the previous Government benchmark used: route on ASR confidence.
        "CONFIDENCE_0.55": [(r["confidence"] is not None and r["confidence"] < 0.55)
                            for r in rows],
        # The label itself: what routing would achieve if the classifier were perfect on
        # the labels it was trained on. Separates "labels are good" from "model is good".
        "LABEL_NEED_CURATOR": [r["labels"]["need_curator"] == "YES" for r in rows],
    }

    if a.predictions and a.predictions.is_file():
        probs = {p["record_id"]: float(p["need_curator_prob"]) for p in jl(a.predictions)}
        missing = [r["record_id"] for r in rows if r["record_id"] not in probs]
        if missing:
            print(f"WARNING: no prediction for {len(missing)} segments; they keep RAW")
        systems[f"ROUTED@{a.threshold}"] = [
            probs.get(r["record_id"], 0.0) >= a.threshold for r in rows]
    else:
        print("No --predictions given: reporting the bounds and the label-oracle only.\n"
              "Run the trained model over dev and pass its need_curator probabilities to\n"
              "score the real ROUTED system.\n")

    results = {}
    for name, flags in systems.items():
        s = score(rows, system(rows, flags))
        s["routed"] = sum(flags)
        s["routed_fraction"] = round(sum(flags) / max(1, len(rows)), 4)
        # Every routed segment is one DeepSeek API call that RAW would not have made.
        s["api_calls"] = sum(flags)
        results[name] = s

    base = results["RAW"]["wer"]
    print(f"{'system':22s} {'WER':>8} {'ΔWER':>9} {'CER':>8} {'sim':>7} {'exact':>7} "
          f"{'routed':>7} {'calls':>6}")
    for name, s in results.items():
        print(f"{name:22s} {s['wer']:8.4f} {base - s['wer']:+9.4f} {s['cer']:8.4f} "
              f"{s['similarity']:7.4f} {s['exact_match']:7.4f} "
              f"{s['routed_fraction']:7.2%} {s['api_calls']:6d}")

    out = {"dev_file": str(a.dev), "segments": len(rows),
           "audio_jobs": sorted({r["audio_job_id"] for r in rows}),
           "threshold": a.threshold, "systems": results,
           "note": "WER/CER use router_eval_core (casefolded, punctuation stripped) so they "
                   "are comparable with the Government routing benchmark; `similarity` is "
                   "computed on raw strings and is the only column that sees punctuation."}
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nwrote", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
