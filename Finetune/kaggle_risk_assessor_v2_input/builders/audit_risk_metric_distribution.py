#!/usr/bin/env python3
"""Read the thresholds for Risk Assessor V2 off the real metric distribution.

Section C of the task forbids fabricating a threshold. This script computes every metric on
all 731 Workshop segments, prints the distribution, and reports how many segments each
candidate cut-point would move — so the rule in `build_risk_assessor_v2.py` is chosen from
evidence and can be re-derived by anyone.
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from risk_metrics import compare  # noqa: E402

V1 = ROOT / "Finetune/curator_finetune/data/risk_assessor_v1"


def jl(p: Path):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def q(vals, *ps):
    v = sorted(vals)
    return [round(v[min(len(v) - 1, int(p * len(v)))], 4) for p in ps]


def main() -> int:
    rows = jl(V1 / "risk_labels.jsonl") + jl(V1 / "review_queue.jsonl")
    mets = [(r, compare(r["text_raw"], r["gold_text"], r["deepseek_cleaned"])) for r in rows]
    with_ds = [(r, m) for r, m in mets if m["has_deepseek"]]
    print(f"segments {len(mets)}, with DeepSeek output {len(with_ds)}\n")

    print("=== RAW vs GOLD (does RAW need correction at all?) ===")
    for k in ("raw_to_gold_wer", "raw_to_gold_cer", "raw_to_gold_similarity"):
        v = [m[k] for _, m in mets]
        print(f"  {k:32s} p10 {q(v,.1)[0]:>8} p25 {q(v,.25)[0]:>8} med {q(v,.5)[0]:>8} "
              f"p75 {q(v,.75)[0]:>8} p90 {q(v,.9)[0]:>8} mean {statistics.mean(v):.4f}")
    exact = sum(1 for _, m in mets if m["raw_to_gold_wer"] == 0.0)
    print(f"  RAW content == GOLD content (normalised WER exactly 0): {exact} / {len(mets)}")
    for t in (0.0, 0.01, 0.02, 0.03, 0.05, 0.08, 0.10):
        n = sum(1 for _, m in mets if m["raw_to_gold_wer"] <= t)
        print(f"    raw_to_gold_wer <= {t:<5} -> {n:4d} segments ({n/len(mets):.1%})")

    print("\n=== DeepSeek gains ===")
    for k in ("deepseek_gain_wer", "deepseek_gain_cer", "deepseek_gain_similarity",
              "punctuation_gain", "deepseek_content_preserved"):
        v = [m[k] for _, m in with_ds]
        print(f"  {k:32s} p10 {q(v,.1)[0]:>8} p25 {q(v,.25)[0]:>8} med {q(v,.5)[0]:>8} "
              f"p75 {q(v,.75)[0]:>8} p90 {q(v,.9)[0]:>8} mean {statistics.mean(v):.4f}")

    zero_wer = sum(1 for _, m in with_ds if m["deepseek_gain_wer"] == 0.0)
    zero_both = sum(1 for _, m in with_ds
                    if m["deepseek_gain_wer"] == 0.0 and m["punctuation_gain"] <= 0)
    punct_only = sum(1 for _, m in with_ds
                     if m["deepseek_gain_wer"] <= 0 and m["punctuation_gain"] > 0.05)
    ident = sum(1 for _, m in with_ds if m["deepseek_identical_to_raw"])
    print(f"\n  deepseek_gain_wer exactly 0.0        : {zero_wer} "
          f"({zero_wer/len(with_ds):.1%})  <- V1 called ALL of these 'no improvement'")
    print(f"    ...of which punctuation_gain <= 0  : {zero_both} (genuinely nothing)")
    print(f"  content gain <=0 but punct gain >0.05: {punct_only}  <- punctuation-only work")
    print(f"  DeepSeek output identical to RAW     : {ident}")

    print("\n=== candidate cut-points for 'DeepSeek clearly better' ===")
    for t in (0.02, 0.03, 0.05, 0.08, 0.10):
        n = sum(1 for _, m in with_ds if m["deepseek_gain_wer"] >= t)
        ns = sum(1 for _, m in with_ds if m["deepseek_gain_similarity"] >= t)
        print(f"  gain_wer >= {t:<5} -> {n:4d} | gain_similarity >= {t:<5} -> {ns:4d}")
    print("\n=== candidate cut-points for 'DeepSeek worse' ===")
    for t in (-0.02, -0.03, -0.05, -0.08):
        n = sum(1 for _, m in with_ds if m["deepseek_gain_wer"] <= t)
        print(f"  gain_wer <= {t:<6} -> {n:4d} segments")

    print("\n=== agreement of the two directions (wer vs unnormalised similarity) ===")
    agree = Counter()
    for _, m in with_ds:
        sw = "+" if m["deepseek_gain_wer"] > 0 else ("-" if m["deepseek_gain_wer"] < 0 else "0")
        ss = "+" if m["deepseek_gain_similarity"] > 0 else ("-" if m["deepseek_gain_similarity"] < 0 else "0")
        agree[f"wer{sw} sim{ss}"] += 1
    for k, v in agree.most_common():
        print(f"  {k:14s} {v:4d}")

    print("\n=== V1 need_curator vs the metrics, to show the shortcut ===")
    c = Counter((r["labels"]["asr_risk"], r["labels"]["need_curator"]) for r, _ in mets)
    for k, v in sorted(c.items()):
        print(f"  asr_risk {k[0]:6s} -> need_curator {k[1]:3s} : {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
