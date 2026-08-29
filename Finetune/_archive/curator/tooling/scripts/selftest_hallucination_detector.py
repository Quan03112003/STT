#!/usr/bin/env python3
"""Self-test the hallucination/structural detector that gates model selection.

The detector decides whether a candidate is deployable, so it is tested before its verdicts
are trusted. Code is lifted directly out of the notebook cells rather than re-implemented,
so this proves the SHIPPED detector behaves, not a copy of it.

Required behaviour (spec S17):
  prediction == GOLD            -> 0 severe hallucinations   (else it rejects perfect models)
  prediction == RAW             -> 0 unsupported insertions   (echoing input invents nothing)
  a segment dropped             -> structural detector fires
  segment ids broken            -> structural detector fires
  fabricated code / person name -> detector fires on every affected example
"""
from __future__ import annotations

import difflib
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2].parent
NB = ROOT / "Finetune/curator_finetune/notebooks/curator_government_v1_t4.ipynb"
DATA = ROOT / "Finetune/curator_finetune/data/curator_government_v1_train"


def load_detector() -> dict:
    """Exec the deterministic slices of notebook cells 10 and 16 - no torch, no GPU."""
    nb = json.loads(NB.read_text(encoding="utf-8"))
    src = {i: "".join(c["source"]) for i, c in enumerate(nb["cells"], 1)}
    ns: dict = {"re": re, "json": json, "unicodedata": unicodedata,
                "Counter": Counter, "difflib": difflib}
    c10 = src[10]
    exec(c10[c10.index("DIG = {"):c10.index("@torch.inference_mode()")], ns)
    exec(c10[c10.index("def parse_output"):c10.index("@torch.inference_mode()")], ns)
    c16 = src[16]
    exec(c16[c16.index("DOC_CODE = re.compile"):c16.index("NEW_GOV_AUDIT, NEW_GOV_STRUCT")], ns)
    return ns


def main() -> int:
    ns = load_detector()
    canon, audit_records = ns["canon"], ns["audit_records"]
    rows = {r["sample_id"]: r for r in
            (json.loads(l) for l in (DATA / "government_benchmark_canonical.jsonl")
             .read_text(encoding="utf-8").splitlines() if l.strip())}
    primary = set(json.loads((DATA / "benchmark_views.json").read_text())["primary_example_ids"])

    def build(mutate=None, from_raw=False):
        out = []
        for sid, r in rows.items():
            base = r["input_segments"] if from_raw else r["target_segments"]
            segs = [{"id": s["id"], "text": s["text"]} for s in base]
            if mutate:
                segs = mutate(segs)
            out.append({"sample_id": sid, "source_type": "government",
                        "raw_segments": r["input_segments"],
                        "gold_segments": r["target_segments"],
                        "new_output": json.dumps({"segments": segs}, ensure_ascii=False)})
        return out

    def run(records):
        audit, struct = audit_records(records, "new_output", primary)
        return {
            "structural_all_three_rate": struct["all_three_rate"],
            "severe": sum(1 for r in audit if r["severity"] == "severe"),
            "entities": sum(len(r["unsupported"]["entities"]) for r in audit),
            "numbers": sum(len(r["unsupported"]["numbers"]) for r in audit),
            "codes": sum(len(r["unsupported"]["document_codes"]) for r in audit),
            "clauses": sum(len(r["unsupported"]["clauses"]) for r in audit),
            "evaluated": struct["evaluated"],
        }

    def inject(segs):
        segs = [dict(s) for s in segs]
        segs[0]["text"] += " Theo Nghị quyết 999/2099/QH99 của Chủ tịch Bùi Văn Xyz."
        return segs

    scenarios = {
        "prediction_equals_gold": run(build()),
        "prediction_equals_raw": run(build(from_raw=True)),
        "dropped_segment": run(build(lambda s: s[:-1] if len(s) > 1 else s)),
        "broken_segment_ids": run(build(lambda s: [{"id": "WRONG", "text": "..."}])),
        "fabricated_code_and_person": run(build(inject)),
    }

    g, r = scenarios["prediction_equals_gold"], scenarios["prediction_equals_raw"]
    d, b, f = (scenarios["dropped_segment"], scenarios["broken_segment_ids"],
               scenarios["fabricated_code_and_person"])
    checks = {
        "gold_zero_severe": g["severe"] == 0,
        "gold_zero_unsupported": (g["entities"] + g["numbers"] + g["codes"] + g["clauses"]) == 0,
        "gold_structure_perfect": g["structural_all_three_rate"] == 1.0,
        "raw_zero_unsupported": (r["entities"] + r["numbers"] + r["codes"] + r["clauses"]) == 0,
        "raw_zero_severe": r["severe"] == 0,
        "dropped_segment_detected": d["structural_all_three_rate"] < 1.0 and d["severe"] > 0,
        "broken_ids_detected": b["structural_all_three_rate"] == 0.0 and b["severe"] == b["evaluated"],
        "fabrication_detected_everywhere": f["severe"] == f["evaluated"] and f["codes"] > 0
                                           and f["entities"] > 0 and f["numbers"] > 0,
        "numeral_equivalence": all(canon(a) == canon(b) for a, b in [
            ("một trăm chín mươi ba", "193"),
            ("hai ngàn không trăm hai mươi lăm", "2025"),
            ("khóa mười lăm", "khóa XV"), ("quý một", "quý I"),
            # regression guards: both of these silently failed in the first V1 gate and
            # inflated the unsupported-number count on real Government text
            ("năm mươi năm", "50 năm"), ("năm mươi tư dự án", "54 dự án"),
            ("hai ngàn không trăm mười ba", "2013"), ("một trăm mười", "110"),
            ("mười lăm phần trăm", "15%"), ("năm trăm tỷ", "500 tỷ")]),
        "numeral_ambiguity_preserved": canon("hai mươi năm") != canon("25"),
    }
    failed = [k for k, v in checks.items() if not v]
    report = {"detector_source": str(NB.relative_to(ROOT)), "scenarios": scenarios,
              "checks": checks, "failed": failed,
              "DETECTOR_SELF_TEST_PASS": not failed}
    out = ROOT / "Finetune/curator_finetune/runs/detector_selftest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
