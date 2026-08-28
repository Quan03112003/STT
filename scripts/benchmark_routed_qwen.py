#!/usr/bin/env python3
"""ROUTED_QWEN vs DEEPSEEK_ALL vs RAW vs the label oracle, on the frozen V2.1 dev split.

Answers the production question, not the classifier question: if the trained Risk Assessor
decides which segments reach DeepSeek, how much of DeepSeek-All's quality survives, and how
many API calls are saved?

Threshold is chosen on the production objective (calls saved vs quality retained), NOT on
best F1 - a threshold that maximises F1 can still route far more segments than it needs to.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import router_eval_core as EV  # noqa: E402
from risk_metrics import similarity  # noqa: E402

D = ROOT / "Finetune/curator_finetune/data/risk_assessor_v2_1"


def jl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


class Scorer:
    """Precomputes per-segment distances once, then combines them per routing decision.

    WER and CER are ratios of SUMMED edit distances, so the score of any routing decision is
    a sum over per-segment values that never change. Recomputing Levenshtein for all 254
    segments at each of 20 thresholds is 40x the work for identical numbers - and slow
    enough to time out, since these transcripts are long.
    """

    def __init__(self, rows):
        self.n = len(rows)
        self.ref_words = self.ref_chars = 0
        self.raw, self.ds = [], []
        for r in rows:
            g = r["gold_text"]
            gw, gc = EV.norm_text(g).split(), list(EV.norm_text(g))
            self.ref_words += len(gw)
            self.ref_chars += len(gc)
            for key, text in (("raw", r["text_raw"]),
                              ("ds", r["deepseek_cleaned"] or r["text_raw"])):
                hw, hc = EV.norm_text(text).split(), list(EV.norm_text(text))
                rec = {"wd": EV.distance(gw, hw), "cd": EV.distance(gc, hc),
                       "sim": similarity(text, g),
                       "exact": 1 if EV.norm_text(g) == EV.norm_text(text) else 0}
                (self.raw if key == "raw" else self.ds).append(rec)

    def score(self, flags):
        picked = [self.ds[i] if f else self.raw[i] for i, f in enumerate(flags)]
        return {
            "wer": round(sum(p["wd"] for p in picked) / max(1, self.ref_words), 6),
            "cer": round(sum(p["cd"] for p in picked) / max(1, self.ref_chars), 6),
            "similarity": round(sum(p["sim"] for p in picked) / self.n, 6),
            "exact_match": round(sum(p["exact"] for p in picked) / self.n, 4),
        }


def confusion(pred, y):
    tp = sum(1 for p, t in zip(pred, y) if p and t)
    fp = sum(1 for p, t in zip(pred, y) if p and not t)
    tn = sum(1 for p, t in zip(pred, y) if not p and not t)
    fn = sum(1 for p, t in zip(pred, y) if not p and t)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4)}


def auroc_auprc(probs, y):
    """Rank-based AUROC (ties averaged) and step-wise AUPRC. No sklearn on this machine."""
    n_pos, n_neg = sum(y), len(y) - sum(y)
    if not n_pos or not n_neg:
        return None, None
    order = sorted(range(len(probs)), key=lambda i: probs[i])
    ranks = [0.0] * len(probs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and probs[order[j + 1]] == probs[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    auroc = (sum(r for r, t in zip(ranks, y) if t) - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)
    desc = sorted(range(len(probs)), key=lambda i: -probs[i])
    tp = fp = 0
    prev_rec, auprc = 0.0, 0.0
    for i in desc:
        if y[i]:
            tp += 1
        else:
            fp += 1
        rec, prec = tp / n_pos, tp / (tp + fp)
        auprc += (rec - prev_rec) * prec
        prev_rec = rec
    return round(auroc, 4), round(auprc, 4)


def classify_reason(r):
    """Why this segment needed the Curator - drives the false-negative breakdown."""
    m, lab = r["metrics"], r["labels"]
    tags = []
    if lab["number_risk"] in ("MEDIUM", "HIGH"):
        tags.append("number/date")
    if lab["technical_risk"] in ("MEDIUM", "HIGH"):
        tags.append("technical term")
    if lab["abnormal_risk"] in ("MEDIUM", "HIGH"):
        tags.append("abnormal ASR")
    if m["deepseek_gain_wer"] <= 0 and (m["punctuation_gain"] or 0) > 0.05:
        tags.append("punctuation")
    return tags or ["other"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dev", type=Path, default=D / "dev.jsonl")
    ap.add_argument("--predictions", type=Path, default=D / "dev_need_curator_probs.jsonl")
    ap.add_argument("--out", type=Path, default=D / "routing_benchmark_qwen.json")
    a = ap.parse_args()

    dev = jl(a.dev)
    probs_by_id = {p["record_id"]: float(p["need_curator_prob"]) for p in jl(a.predictions)}
    rows = [r for r in dev if r["dataset"] == "workshop" and r["deepseek_cleaned"]
            and r["record_id"] in probs_by_id]
    probs = [probs_by_id[r["record_id"]] for r in rows]
    y = [1 if r["labels"]["need_curator"] == "YES" else 0 for r in rows]
    N = len(rows)
    print(f"dev workshop segments: {N}   audio jobs: "
          f"{sorted({r['audio_job_id'][:8] for r in rows})}")
    print(f"label positives: {sum(y)} ({sum(y)/N:.1%})\n")

    sc = Scorer(rows)
    score = sc.score  # noqa: F811 - same signature, precomputed
    RAW = sc.score([False] * N)
    ALL = sc.score([True] * N)
    LBL = sc.score([v == 1 for v in y])
    ORC = sc.score([(r["metrics"]["deepseek_gain_wer"] > 0
                     or (r["metrics"]["deepseek_gain_wer"] == 0
                         and r["metrics"]["deepseek_gain_similarity"] > 0)) for r in rows])
    CONF = sc.score([(r["confidence"] is not None and r["confidence"] < 0.55)
                     for r in rows])
    denom = RAW["wer"] - ALL["wer"]

    def retained(w):
        return (RAW["wer"] - w) / denom if denom else float("nan")

    print("=== 1. THRESHOLD SWEEP (real measured numbers) ===")
    print(f"{'thr':>5} {'prec':>6} {'rec':>6} {'F1':>6} {'routed':>7} {'route%':>7} "
          f"{'calls':>6} {'WER':>8} {'CER':>8} {'sim':>7} {'exact':>7} {'qual%':>7}")
    sweep = []
    for i in range(0, 20):
        t = i / 20
        pred = [p >= t for p in probs]
        s = sc.score(pred)
        c = confusion(pred, y)
        calls = sum(pred)
        q = retained(s["wer"])
        sweep.append({"threshold": round(t, 3), **c, "routed": calls,
                      "route_pct": round(calls / N, 4), "api_calls": calls, **s,
                      "quality_retained": round(q, 4),
                      "call_reduction": round(1 - calls / N, 4)})
        print(f"{t:5.2f} {c['precision']:6.3f} {c['recall']:6.3f} {c['f1']:6.3f} "
              f"{calls:7d} {calls/N:7.1%} {calls:6d} {s['wer']:8.4f} {s['cer']:8.4f} "
              f"{s['similarity']:7.4f} {s['exact_match']:7.4f} {q:7.1%}")

    # Production objective: cheapest operating point that keeps >=90% of DeepSeek-All's
    # gain. threshold 0.0 is excluded - it routes everything, so it IS DeepSeek-All and
    # reports 100% quality at 0% saving. Calling that "the chosen operating point" would
    # dress up a non-router as a perfect one.
    routing = [r for r in sweep if r["call_reduction"] >= 0.05]
    eligible = [r for r in routing if r["quality_retained"] >= 0.90]
    degenerate = not eligible
    if eligible:
        chosen = min(eligible, key=lambda r: r["api_calls"])
    else:
        # Nothing hits the bar. Report the best quality-per-call point that still saves
        # calls, and say plainly that the objective was not met.
        chosen = max(routing, key=lambda r: r["quality_retained"])
    best_f1 = max(sweep, key=lambda r: r["f1"])
    if degenerate:
        print("\n*** NO threshold that saves calls retains >=90% of DEEPSEEK_ALL quality. ***")
        print("    Reporting the best quality-retaining point that still reduces calls.")
    print(f"\nchosen threshold: {chosen['threshold']}  "
          f"(objective met: {not degenerate})")
    print(f"best-F1 threshold (for reference only):                     {best_f1['threshold']}")

    auroc, auprc = auroc_auprc(probs, y)
    print(f"\nAUROC {auroc}   AUPRC {auprc}   (positive rate {sum(y)/N:.4f})")

    print("\n=== 9. FINAL COMPARISON ===")
    print(f"{'system':22s} {'WER':>8} {'CER':>8} {'sim':>7} {'exact':>7} {'calls':>6} "
          f"{'callRed':>8} {'qual':>8}")
    table = {}
    for name, s, calls in (("RAW", RAW, 0), ("DEEPSEEK_ALL", ALL, N),
                           ("CONFIDENCE_0.55", CONF,
                            sum(1 for r in rows if r["confidence"] is not None
                                and r["confidence"] < 0.55)),
                           ("LABEL_NEED_CURATOR", LBL, sum(y)),
                           ("ORACLE", ORC, sum(1 for r in rows
                                               if r["metrics"]["deepseek_gain_wer"] > 0
                                               or (r["metrics"]["deepseek_gain_wer"] == 0
                                                   and r["metrics"]["deepseek_gain_similarity"] > 0))),
                           (f"ROUTED_QWEN@{chosen['threshold']}",
                            {k: chosen[k] for k in ("wer", "cer", "similarity", "exact_match")},
                            chosen["api_calls"])):
        q = retained(s["wer"])
        table[name] = {**s, "api_calls": calls, "call_reduction": round(1 - calls / N, 4),
                       "quality_retained": round(q, 4)}
        print(f"{name:22s} {s['wer']:8.4f} {s['cer']:8.4f} {s['similarity']:7.4f} "
              f"{s['exact_match']:7.4f} {calls:6d} {1-calls/N:8.1%} {q:8.1%}")

    thr = chosen["threshold"]
    pred = [p >= thr for p in probs]
    print(f"\n=== 3. ROUTED_QWEN @ {thr} confusion ===")
    print(json.dumps(confusion(pred, y), indent=2))

    print("\n=== 6. FALSE NEGATIVES (predicted NO, label YES) — the dangerous class ===")
    fns = [(r, p) for r, p, t, pr in zip(rows, probs, y, pred) if t == 1 and not pr]
    reasons = Counter(x for r, _ in fns for x in classify_reason(r))
    print(f"count {len(fns)}   reasons: {dict(reasons)}\n")
    for r, p in sorted(fns, key=lambda x: -x[1])[:10]:
        m = r["metrics"]
        print(f"- {r['segment_id']} prob={p:.4f} label=YES pred=NO  "
              f"rawWER={m['raw_to_gold_wer']:.4f} dsWER={m['deepseek_to_gold_wer']:.4f} "
              f"punctGain={m['punctuation_gain']:.3f}  [{', '.join(classify_reason(r))}]")
        print(f"    RAW : {r['text_raw'][:110]}")
        print(f"    DS  : {(r['deepseek_cleaned'] or '')[:110]}")
        print(f"    GOLD: {r['gold_text'][:110]}")

    print("\n=== 7. FALSE POSITIVES (predicted YES, label NO) — wasted calls ===")
    fps = [(r, p) for r, p, t, pr in zip(rows, probs, y, pred) if t == 0 and pr]
    print(f"count {len(fps)}   reasons: "
          f"{dict(Counter(x for r, _ in fps for x in classify_reason(r)))}\n")
    for r, p in sorted(fps, key=lambda x: -x[1])[:5]:
        m = r["metrics"]
        print(f"- {r['segment_id']} prob={p:.4f}  gainWER={m['deepseek_gain_wer']:+.4f} "
              f"gainSim={m['deepseek_gain_similarity']:+.4f}")
        print(f"    RAW : {r['text_raw'][:100]}")

    print("\n=== 8. NEED-CURATOR RECALL BY RISK CLASS ===")
    per_risk = {}
    for head in ("asr_risk", "technical_risk", "number_risk", "abnormal_risk"):
        sub = [(r, pr, t) for r, pr, t in zip(rows, pred, y)
               if r["labels"][head] == "HIGH" and t == 1]
        if sub:
            rec = sum(1 for _, pr, _ in sub if pr) / len(sub)
            per_risk[f"{head}=HIGH"] = {"positives": len(sub), "recall": round(rec, 4),
                                        "missed": sum(1 for _, pr, _ in sub if not pr)}
            print(f"  {head:16s} HIGH  positives={len(sub):3d}  recall={rec:.4f}  "
                  f"missed={sum(1 for _, pr, _ in sub if not pr)}")
        else:
            print(f"  {head:16s} HIGH  no positive examples in dev")

    out = {"segments": N, "audio_jobs": sorted({r["audio_job_id"] for r in rows}),
           "label_positive_rate": round(sum(y) / N, 4),
           "chosen_threshold": thr, "best_f1_threshold": best_f1["threshold"],
           "objective_met": not degenerate,
           "threshold_objective": "cheapest operating point retaining >=90% of DEEPSEEK_ALL gain",
           "auroc": auroc, "auprc": auprc,
           "confusion_at_chosen": confusion(pred, y),
           "systems": table, "sweep": sweep,
           "false_negatives": {"count": len(fns), "reasons": dict(reasons)},
           "false_positives": {"count": len(fps)},
           "recall_by_risk_class": per_risk,
           "head_metrics_note": "see qwen_dev_head_metrics.json"}
    a.out.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nwrote", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
