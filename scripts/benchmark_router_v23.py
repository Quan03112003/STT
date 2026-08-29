#!/usr/bin/env python3
"""Benchmark Risk Assessor V2.3 vs V2.1 as a DeepSeek router. No training, no relabeling.

PRE-REGISTERED THRESHOLD RULE (fixed before any result was inspected):

  Primary   : the LOWEST DeepSeek call rate whose quality_retained >= 0.95
              on the selection set. The router exists to cut cost while holding
              quality, so "cheapest point that still keeps 95% of the achievable
              WER gain" is the operational objective, not raw F1.
  Secondary : the F1-optimal threshold, reported for reference only.

SELECTION SET = V2.3 dev rows carrying a need_curator label, EXCLUDING workshop.
Workshop is excluded on purpose: it is the head-to-head comparison set in step 3,
and tuning a threshold on it would hand V2.3 an advantage V2.1 never had.

Government BenchmarkV1 is NEVER used for threshold selection.
"""
from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "Finetune/curator_finetune/data/risk_assessor_v2_3/dev.jsonl"
P23 = ROOT / "Finetune/curator_finetune/kaggle_risk_assessor/output_v23/dev_need_curator_probs.jsonl"
OUT = ROOT / "Finetune/curator_finetune/benchmarks/router_v23"
QUALITY_FLOOR = 0.95
GRID = [round(0.01 * i, 2) for i in range(1, 100)]


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8")]


def words(t):
    return len((t or "").split())


def rowinfo(r):
    """Per-row WER against gold, plus gold length for corpus-level (micro) weighting."""
    m = r.get("metrics") or {}
    raw, ds = m.get("raw_to_gold_wer"), m.get("deepseek_to_gold_wer")
    if raw is None or ds is None:
        return None
    return {"raw_wer": float(raw), "ds_wer": float(ds), "ref": words(r.get("gold_text"))}


def corpus(rows, decide):
    """decide(row)->bool route-to-DeepSeek. Returns micro WER + call stats."""
    e_raw = e_ds = e_rt = ref = 0.0
    calls = 0
    for r in rows:
        i = r["_i"]
        w = i["ref"] or 1
        e_raw += i["raw_wer"] * w
        e_ds += i["ds_wer"] * w
        route = decide(r)
        e_rt += (i["ds_wer"] if route else i["raw_wer"]) * w
        calls += int(route)
        ref += w
    raw_wer, ds_wer, rt_wer = e_raw / ref, e_ds / ref, e_rt / ref
    denom = raw_wer - ds_wer
    return {
        "n": len(rows), "raw_wer": raw_wer, "deepseek_all_wer": ds_wer, "routed_wer": rt_wer,
        "quality_retained": (raw_wer - rt_wer) / denom if abs(denom) > 1e-12 else None,
        "call_rate": calls / len(rows), "call_reduction": 1 - calls / len(rows), "calls": calls,
    }


def confusion(rows, thr, probkey="_p"):
    tp = fp = fn = tn = 0
    for r in rows:
        yes = r[probkey] >= thr
        pos = r["_label"] == "YES"
        tp += yes and pos; fp += yes and not pos
        fn += (not yes) and pos; tn += (not yes) and not pos
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": prec, "recall": rec, "f1": f1}


def main():
    dev = {r["record_id"]: r for r in load(DEV)}
    probs = load(P23)
    rows = []
    for p in probs:
        r = dev.get(p["record_id"])
        if r is None or p.get("label") not in ("YES", "NO"):
            continue
        i = rowinfo(r)
        if i is None:
            continue
        r = dict(r); r["_p"] = float(p["need_curator_prob"]); r["_label"] = p["label"]; r["_i"] = i
        rows.append(r)

    sel = [r for r in rows if r["dataset"] != "workshop"]
    print(f"selection set (non-workshop dev w/ need_curator + WER): {len(sel)}")
    from collections import Counter
    print(" ", Counter(r["dataset"] for r in sel), Counter(r["_label"] for r in sel))
    if not sel:
        return 2

    sweep = []
    for t in GRID:
        c = corpus(sel, lambda r, t=t: r["_p"] >= t)
        c["threshold"] = t; c.update(confusion(sel, t))
        sweep.append(c)

    ok = [c for c in sweep if c["quality_retained"] is not None and c["quality_retained"] >= QUALITY_FLOOR]
    primary = min(ok, key=lambda c: c["call_rate"]) if ok else None
    secondary = max(sweep, key=lambda c: c["f1"])

    print(f"\nno-route baseline raw WER {sweep[0]['raw_wer']:.4f} | all-DeepSeek {sweep[0]['deepseek_all_wer']:.4f}")
    print(f"\n{'thr':>5} {'routedWER':>10} {'qual_ret':>9} {'call%':>7} {'prec':>6} {'rec':>6} {'f1':>6}")
    for c in sweep:
        if round(c["threshold"] * 100) % 5 == 0:
            q = c["quality_retained"]
            print(f"{c['threshold']:5.2f} {c['routed_wer']:10.4f} {(q if q is not None else float('nan')):9.4f} "
                  f"{c['call_rate']*100:6.1f}% {c['precision']:6.3f} {c['recall']:6.3f} {c['f1']:6.3f}")

    if primary is None:
        print(f"\nNO threshold reaches quality_retained >= {QUALITY_FLOOR} -- falling back to F1-optimal")
        primary = secondary
        rule = f"fallback:f1_optimal (no point met quality_retained>={QUALITY_FLOOR})"
    else:
        rule = f"lowest call_rate with quality_retained>={QUALITY_FLOOR}"

    OUT.mkdir(parents=True, exist_ok=True)
    frozen = {
        "frozen_threshold": primary["threshold"], "rule": rule, "quality_floor": QUALITY_FLOOR,
        "selection_set": {"n": len(sel), "datasets": dict(Counter(r["dataset"] for r in sel)),
                          "excludes": "workshop (held out for the V2.1-vs-V2.3 head-to-head)",
                          "never_used": "government_benchmark_v1"},
        "at_frozen_threshold": primary, "f1_optimal_reference": secondary,
        "model": "risk_assessor_v2_3 (khiemkk/risk-assessor-qwen3b-v23 v1)",
    }
    (OUT / "frozen_threshold.json").write_text(json.dumps(frozen, indent=2, default=float) + "\n")
    (OUT / "selection_sweep.json").write_text(json.dumps(sweep, indent=2, default=float) + "\n")
    print(f"\n=== FROZEN THRESHOLD {primary['threshold']:.2f} ({rule}) ===")
    print(f"  routed WER {primary['routed_wer']:.4f}  quality_retained {primary['quality_retained']:.4f}  "
          f"call rate {primary['call_rate']*100:.1f}%")
    print(f"  f1-optimal reference: thr {secondary['threshold']:.2f} f1 {secondary['f1']:.3f} "
          f"call {secondary['call_rate']*100:.1f}%")
    return 0


if __name__ == "__main__":
    from collections import Counter
    raise SystemExit(main())
