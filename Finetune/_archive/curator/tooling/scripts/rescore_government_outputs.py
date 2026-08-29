#!/usr/bin/env python3
"""Re-score saved kernel generations locally with the CURRENT detector. No GPU, no API.

The kernel persists every generation it made, so when the detector is corrected the whole
safety verdict can be recomputed from those exact outputs instead of burning another T4 run.
Model outputs are read-only here; only the audit is recomputed.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NB = ROOT / "Finetune/curator_finetune/notebooks/curator_government_v1_t4.ipynb"


def load_detector() -> dict:
    nb = json.loads(NB.read_text(encoding="utf-8"))
    src = {i: "".join(c["source"]) for i, c in enumerate(nb["cells"], 1)}
    ns: dict = {"re": re, "json": json, "unicodedata": unicodedata,
                "Counter": Counter, "difflib": difflib}
    c10 = src[10]
    exec(c10[c10.index("DIG = {"):c10.index("@torch.inference_mode()")], ns)
    exec(c10[c10.index("def parse_output"):c10.index("@torch.inference_mode()")], ns)
    exec(c10[c10.index("def distance"):c10.index("def parse_output")], ns)
    c16 = src[16]
    exec(c16[c16.index("DOC_CODE = re.compile"):c16.index("NEW_GOV_AUDIT, NEW_GOV_STRUCT")], ns)
    return ns


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--experiment", required=True)
    a = ap.parse_args()
    run = Path(a.run_dir)
    ns = load_detector()
    audit_records, rate, parse_output, joined = (
        ns["audit_records"], ns["rate"], ns["parse_output"], ns["joined"])

    views = json.loads((ROOT / "Finetune/curator_finetune/data/curator_government_v1_train"
                        / "benchmark_views.json").read_text(encoding="utf-8"))
    primary = set(views["primary_example_ids"])

    def find(name):
        hits = sorted(p for p in run.rglob(name) if p.is_file())
        return hits[0] if hits else None

    fb_all = jl(find("fallback_outputs.jsonl"))
    new_gov = jl(find("government_outputs.jsonl"))
    new_dev = jl(find("government_dev_outputs.jsonl"))
    new_leg = jl(find("legacy_outputs.jsonl"))

    gov_ids = {r["sample_id"] for r in new_gov}
    dev_ids = {r["sample_id"] for r in new_dev}
    fb_gov = [r for r in fb_all if r["sample_id"] in gov_ids and r["source_type"] == "government"]
    fb_dev = [r for r in fb_all if r["sample_id"] in dev_ids and r["source_type"] == "government_dev"]
    fb_leg = [r for r in fb_all if r["source_type"] in ("workshop", "public")]

    def score(records, key, view=None):
        rows, struct = audit_records(records, key, view)
        sel = [r for r in records if view is None or r["sample_id"] in view]
        refs = [joined(r["gold_segments"]) for r in sel]
        hyps = [joined(parse_output(r[key])[1]) for r in sel]
        raws = [joined(r["raw_segments"]) for r in sel]
        return {
            "count": len(sel),
            "WER": round(rate(refs, hyps), 4), "CER": round(rate(refs, hyps, True), 4),
            "raw_WER": round(rate(refs, raws), 4),
            "structure_all_three_rate": struct["all_three_rate"],
            "severe": sum(1 for r in rows if r["severity"] == "severe"),
            "unsupported_entities": sum(len(r["unsupported"]["entities"]) for r in rows),
            "unsupported_numbers": sum(len(r["unsupported"]["numbers"]) for r in rows),
            "unsupported_codes": sum(len(r["unsupported"]["document_codes"]) for r in rows),
            "unsupported_clauses": sum(len(r["unsupported"]["clauses"]) for r in rows),
            "unsupported_percent": sum(r["unsupported"]["percent"] for r in rows),
            "by_severity": dict(Counter(r["severity"] for r in rows if r["severity"])),
            "_rows": rows,
        }

    out = {}
    for name, (nrec, frec, key_n, key_f, view) in {
        "government_primary": (new_gov, fb_gov, "new_output", "fallback_output", primary),
        "government_full": (new_gov, fb_gov, "new_output", "fallback_output", None),
        "government_dev": (new_dev, fb_dev, "new_output", "fallback_output", None),
        "legacy": (new_leg, fb_leg, "new_output", "fallback_output", None),
    }.items():
        n, f = score(nrec, key_n, view), score(frec, key_f, view)
        detail = {"new": {k: v for k, v in n.items() if k != "_rows"},
                  "fallback": {k: v for k, v in f.items() if k != "_rows"}}
        detail["delta"] = {
            "WER": round(n["WER"] - f["WER"], 4),
            "severe": n["severe"] - f["severe"],
            "unsupported_entities": n["unsupported_entities"] - f["unsupported_entities"],
            "unsupported_numbers": n["unsupported_numbers"] - f["unsupported_numbers"],
            "structure": round(n["structure_all_three_rate"] - f["structure_all_three_rate"], 4),
        }
        out[name] = detail
        if name == "government_primary":
            out["_primary_severe_rows"] = [
                {k: r[k] for k in ("sample_id", "severity", "reasons", "unsupported")}
                for r in n["_rows"] if r["severity"] == "severe"]

    out["detector"] = "rescored locally with corrected Vietnamese numeral parser"
    dest = ROOT / "Finetune/curator_finetune/runs" / a.experiment / "rescored_metrics.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if not k.startswith("_")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
