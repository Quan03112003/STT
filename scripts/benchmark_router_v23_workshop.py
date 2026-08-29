#!/usr/bin/env python3
"""Step 3: V2.1 vs V2.3 on the EXACT SAME workshop dev rows, at the frozen threshold.

Both models scored these rows as held-out dev; row identity and labels are identical.
Reported two ways:
  (a) frozen threshold 0.29 applied to both -- the operational number, but sensitive to
      each model's probability calibration;
  (b) matched DeepSeek call budget -- each model routes the same NUMBER of rows, ranked
      by its own probability. This isolates ranking quality from calibration and is the
      fair head-to-head, since V2.1 never saw FLEURS/Government and so could not have a
      threshold chosen on the same selection set.
"""
from __future__ import annotations
import json
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "Finetune/curator_finetune/benchmarks/router_v23"
DEV = ROOT / "Finetune/curator_finetune/data/risk_assessor_v2_3/dev.jsonl"
P23 = ROOT / "Finetune/curator_finetune/kaggle_risk_assessor/output_v23/dev_need_curator_probs.jsonl"
P21 = Path("/private/tmp/claude-501/-Users-hunggoodboy-Documents-P-034-P-034/"
           "b422b722-df55-49ce-8654-777a3565a851/scratchpad/v21_out/dev_need_curator_probs.jsonl")
SEVERE = 0.20  # absolute WER worsening that counts as a severe regression


def load(p): return [json.loads(l) for l in open(p, encoding="utf-8")]
def words(t): return len((t or "").split())


def stats(rows, routed):
    e_raw = e_ds = e_rt = ref = 0.0
    for r, go in zip(rows, routed):
        w = words(r.get("gold_text")) or 1
        rw, dw = r["_raw"], r["_ds"]
        e_raw += rw * w; e_ds += dw * w; e_rt += (dw if go else rw) * w; ref += w
    raw, ds, rt = e_raw / ref, e_ds / ref, e_rt / ref
    d = raw - ds
    n = len(rows); c = sum(routed)
    return {"n": n, "raw_wer": raw, "deepseek_all_wer": ds, "routed_wer": rt,
            "quality_retained": (raw - rt) / d if abs(d) > 1e-12 else None,
            "call_rate": c / n, "call_reduction": 1 - c / n, "calls": c}


def prf(rows, routed):
    tp = fp = fn = tn = 0
    for r, go in zip(rows, routed):
        pos = r["_label"] == "YES"
        tp += go and pos; fp += go and not pos; fn += (not go) and pos; tn += (not go) and not pos
    p = tp / (tp + fp) if tp + fp else 0.0
    rc = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": p, "recall": rc,
            "f1": 2 * p * rc / (p + rc) if p + rc else 0.0}


def benefit_errors(rows, routed):
    """Benefit-based errors, independent of the need_curator LABEL.
    FN: DeepSeek would have strictly reduced WER but the router kept RAW.
    FP: router paid for DeepSeek and WER did not improve (or got worse).
    """
    fn = [r for r, go in zip(rows, routed) if not go and r["_ds"] < r["_raw"]]
    fp = [r for r, go in zip(rows, routed) if go and r["_ds"] >= r["_raw"]]
    sev = [r for r, go in zip(rows, routed) if go and (r["_ds"] - r["_raw"]) >= SEVERE]
    return fn, fp, sev


def main():
    thr = json.loads((OUT / "frozen_threshold.json").read_text())["frozen_threshold"]
    dev = {r["record_id"]: r for r in load(DEV)}
    p23 = {p["record_id"]: p for p in load(P23)}
    p21 = {p["record_id"]: p for p in load(P21)}

    rows = []
    for rid in sorted(set(p23) & set(p21)):
        r = dev.get(rid)
        if r is None or r.get("dataset") != "workshop": continue
        if p23[rid].get("label") not in ("YES", "NO"): continue
        m = r.get("metrics") or {}
        if m.get("raw_to_gold_wer") is None or m.get("deepseek_to_gold_wer") is None: continue
        r = dict(r)
        r["_raw"] = float(m["raw_to_gold_wer"]); r["_ds"] = float(m["deepseek_to_gold_wer"])
        r["_p23"] = float(p23[rid]["need_curator_prob"]); r["_p21"] = float(p21[rid]["need_curator_prob"])
        r["_label"] = p23[rid]["label"]
        assert p21[rid]["label"] == r["_label"], rid
        rows.append(r)

    print(f"identical workshop rows scored by BOTH models: {len(rows)}  "
          f"labels {dict(Counter(r['_label'] for r in rows))}")
    if not rows: return 2

    rep = {"frozen_threshold": thr, "n_rows": len(rows), "severe_delta": SEVERE}

    print(f"\n(a) FROZEN THRESHOLD {thr}")
    print(f"{'model':6} {'rawWER':>8} {'dsAllWER':>9} {'routedWER':>10} {'qual_ret':>9} "
          f"{'call%':>7} {'red%':>6} {'prec':>6} {'rec':>6} {'FN':>4} {'FP':>4} {'sev':>4}")
    for tag, key in (("V2.1", "_p21"), ("V2.3", "_p23")):
        routed = [r[key] >= thr for r in rows]
        s = stats(rows, routed); c = prf(rows, routed); fn, fp, sev = benefit_errors(rows, routed)
        rep[f"frozen_{tag}"] = {**s, **c, "benefit_fn": len(fn), "benefit_fp": len(fp), "severe": len(sev)}
        print(f"{tag:6} {s['raw_wer']:8.4f} {s['deepseek_all_wer']:9.4f} {s['routed_wer']:10.4f} "
              f"{s['quality_retained']:9.4f} {s['call_rate']*100:6.1f}% {s['call_reduction']*100:5.1f}% "
              f"{c['precision']:6.3f} {c['recall']:6.3f} {len(fn):4d} {len(fp):4d} {len(sev):4d}")

    # (b) matched budget: route the top-K rows by each model's own probability
    print(f"\n(b) MATCHED CALL BUDGET (same number of DeepSeek calls, ranked by own prob)")
    print(f"{'budget':>7} {'V2.1 routedWER':>15} {'V2.1 qual':>10} {'V2.3 routedWER':>15} {'V2.3 qual':>10}")
    matched = []
    for frac in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        k = max(1, round(frac * len(rows)))
        row = {"budget_frac": frac, "k": k}
        for tag, key in (("V2.1", "_p21"), ("V2.3", "_p23")):
            order = sorted(range(len(rows)), key=lambda i: -rows[i][key])[:k]
            sel = set(order)
            routed = [i in sel for i in range(len(rows))]
            s = stats(rows, routed)
            row[tag] = {"routed_wer": s["routed_wer"], "quality_retained": s["quality_retained"]}
        matched.append(row)
        print(f"{frac*100:6.0f}% {row['V2.1']['routed_wer']:15.4f} {row['V2.1']['quality_retained']:10.4f} "
              f"{row['V2.3']['routed_wer']:15.4f} {row['V2.3']['quality_retained']:10.4f}")
    rep["matched_budget"] = matched

    # step 7 / 8 row-level error files for V2.3 at the frozen threshold
    routed23 = [r["_p23"] >= thr for r in rows]
    fn, fp, sev = benefit_errors(rows, routed23)

    def dump(name, rs, why):
        p = OUT / name
        with open(p, "w", encoding="utf-8") as f:
            for r in sorted(rs, key=lambda r: -(abs(r["_ds"] - r["_raw"]))):
                f.write(json.dumps({
                    "record_id": r["record_id"], "why": why,
                    "need_curator_label": r["_label"], "need_curator_prob_v23": round(r["_p23"], 6),
                    "frozen_threshold": thr,
                    "raw_to_gold_wer": r["_raw"], "deepseek_to_gold_wer": r["_ds"],
                    "wer_delta_deepseek_minus_raw": round(r["_ds"] - r["_raw"], 6),
                    "text_raw": r.get("text_raw"), "deepseek_cleaned": r.get("deepseek_cleaned"),
                    "gold_text": r.get("gold_text"),
                    "need_curator_source": r.get("need_curator_source"),
                }, ensure_ascii=False) + "\n")
        print(f"  wrote {p.name}: {len(rs)} rows")

    print("\nrow-level error files (V2.3 @ frozen threshold):")
    dump("v23_false_negatives.jsonl", fn, "deepseek would have reduced WER but router kept RAW")
    dump("v23_false_positives.jsonl", fp, "router called deepseek but WER did not improve")
    dump("v23_severe_regressions.jsonl", sev, f"routed and WER worsened by >= {SEVERE}")

    (OUT / "workshop_head_to_head.json").write_text(json.dumps(rep, indent=2, default=float) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
