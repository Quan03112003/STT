#!/usr/bin/env python3
"""Step 4: V2.3 router on the frozen Government BenchmarkV1 (77), ONE evaluation.

The threshold is READ from frozen_threshold.json -- it was selected on V2.3 dev
(FLEURS + government_measured, workshop excluded) and is never re-tuned here.
WER uses `router_eval_core.rate`, the verbatim metric prior Government experiments
were graded by, so these numbers are comparable to them.
"""
from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from router_eval_core import rate  # noqa: E402

OUT = ROOT / "Finetune/curator_finetune/benchmarks/router_v23"
ROWS = ROOT / "Finetune/kaggle_risk_assessor_govbench_input/data/gov_benchmark_77.jsonl"
PROBS = OUT / "govbench_need_curator_probs.jsonl"
SEVERE = 0.20


def main():
    rows = [json.loads(l) for l in open(ROWS, encoding="utf-8")]
    raw_wer = rate([r["gold_text"] for r in rows], [r["text_raw"] for r in rows])
    ds_wer = rate([r["gold_text"] for r in rows], [r["deepseek_cleaned"] for r in rows])
    print(f"Government BenchmarkV1: {len(rows)} pairs")
    print(f"  RAW WER          {raw_wer:.4f}")
    print(f"  DeepSeek-All WER {ds_wer:.4f}   (headroom {raw_wer-ds_wer:+.4f})")

    if not PROBS.is_file():
        print(f"\nrouter probabilities not present yet: {PROBS}")
        json.dump({"n": len(rows), "raw_wer": raw_wer, "deepseek_all_wer": ds_wer},
                  open(OUT / "govbench_partial.json", "w"), indent=2)
        return 0

    thr = json.loads((OUT / "frozen_threshold.json").read_text())["frozen_threshold"]
    P = {json.loads(l)["record_id"]: json.loads(l) for l in open(PROBS, encoding="utf-8")}
    miss = [r["record_id"] for r in rows if r["record_id"] not in P]
    if miss:
        print(f"STOP: {len(miss)} rows have no router probability, e.g. {miss[:3]}")
        return 2
    for r in rows:
        r["_p"] = float(P[r["record_id"]]["need_curator_prob"])
        # per-row WER, used only for error attribution (corpus WER below is the headline)
        r["_raw"] = rate([r["gold_text"]], [r["text_raw"]])
        r["_ds"] = rate([r["gold_text"]], [r["deepseek_cleaned"]])

    routed = [r["_p"] >= thr for r in rows]
    hyp = [(r["deepseek_cleaned"] if go else r["text_raw"]) for r, go in zip(rows, routed)]
    rt_wer = rate([r["gold_text"] for r in rows], hyp)
    calls = sum(routed)
    denom = raw_wer - ds_wer
    qr = (raw_wer - rt_wer) / denom if abs(denom) > 1e-12 else None

    # need_curator ground truth on the benchmark is DEFINED by observed benefit:
    # DeepSeek strictly reduced this row's WER.
    truth = [r["_ds"] < r["_raw"] for r in rows]
    tp = sum(a and b for a, b in zip(routed, truth))
    fp = sum(a and not b for a, b in zip(routed, truth))
    fn = sum((not a) and b for a, b in zip(routed, truth))
    tn = sum((not a) and (not b) for a, b in zip(routed, truth))
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    sev = [r for r, go in zip(rows, routed) if go and (r["_ds"] - r["_raw"]) >= SEVERE]

    print(f"\n  frozen threshold {thr}")
    print(f"  Routed WER       {rt_wer:.4f}")
    print(f"  quality_retained {qr:.4f}" if qr is not None else "  quality_retained n/a")
    print(f"  DeepSeek calls   {calls}/{len(rows)} = {calls/len(rows)*100:.1f}%  "
          f"(call reduction {100-calls/len(rows)*100:.1f}%)")
    print(f"  need_curator     precision {prec:.3f}  recall {rec:.3f}  "
          f"tp {tp} fp {fp} fn {fn} tn {tn}")
    print(f"  severe regressions (>= {SEVERE} WER worse, routed): {len(sev)}")

    rep = {"benchmark": "government_benchmark_v1", "n": len(rows), "frozen_threshold": thr,
           "raw_wer": raw_wer, "deepseek_all_wer": ds_wer, "routed_wer": rt_wer,
           "quality_retained": qr, "call_rate": calls / len(rows),
           "call_reduction": 1 - calls / len(rows), "calls": calls,
           "need_curator": {"precision": prec, "recall": rec, "tp": tp, "fp": fp,
                            "fn": fn, "tn": tn},
           "severe_regressions": len(sev), "evaluated_once": True}
    (OUT / "govbench_result.json").write_text(json.dumps(rep, indent=2, default=float) + "\n")

    def dump(name, rs, why):
        with open(OUT / name, "w", encoding="utf-8") as f:
            for r in sorted(rs, key=lambda r: -abs(r["_ds"] - r["_raw"])):
                f.write(json.dumps({
                    "record_id": r["record_id"], "why": why,
                    "need_curator_prob_v23": round(r["_p"], 6), "frozen_threshold": thr,
                    "raw_to_gold_wer": round(r["_raw"], 6),
                    "deepseek_to_gold_wer": round(r["_ds"], 6),
                    "wer_delta_deepseek_minus_raw": round(r["_ds"] - r["_raw"], 6),
                    "text_raw": r["text_raw"], "deepseek_cleaned": r["deepseek_cleaned"],
                    "gold_text": r["gold_text"]}, ensure_ascii=False) + "\n")
        print(f"  wrote {name}: {len(rs)} rows")

    print("\nrow-level error files:")
    dump("govbench_v23_false_negatives.jsonl",
         [r for r, go, t in zip(rows, routed, truth) if not go and t],
         "deepseek would have reduced WER but router kept RAW")
    dump("govbench_v23_false_positives.jsonl",
         [r for r, go, t in zip(rows, routed, truth) if go and not t],
         "router called deepseek but WER did not improve")
    dump("govbench_v23_severe_regressions.jsonl", sev, f"routed and WER worsened >= {SEVERE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
