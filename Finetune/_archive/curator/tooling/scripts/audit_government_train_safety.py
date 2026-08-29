#!/usr/bin/env python3
"""Audit the Government TRAIN/DEV pairs for targets that teach invention.

Diagnosis for spec S22/S24: V1 got measurably MORE hallucinatory after training, so the
question is whether the training targets themselves contain content their own RAW input
never had. For a training pair there is no second reference to appeal to - GOLD *is* the
target - so support is RAW only. A pair whose GOLD introduces an entity, number, document
code or a long clause absent from its RAW is literally a worked example of inventing.

Uses the exact detector shipped in the notebook, so the audit and the model-selection gate
agree by construction. Reports only; removes nothing.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NB = ROOT / "Finetune/curator_finetune/notebooks/curator_government_v1_t4.ipynb"
DATA = ROOT / "Finetune/curator_finetune/data/curator_government_v1_train"
OUT = ROOT / "Finetune/curator_finetune/runs/train_safety_audit.json"


def load_detector() -> dict:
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
    unsupported = ns["unsupported"]
    findings, per_file = [], {}

    for label, fname in (("train", "train_canonical.jsonl"),
                         ("dev", "dev_canonical.jsonl")):
        rows = [json.loads(l) for l in (DATA / fname).read_text(encoding="utf-8").splitlines() if l.strip()]
        bad_examples, bad_segments = set(), 0
        tally = Counter()
        for r in rows:
            raw_by_id = {s["id"]: s["text"] for s in r["input_segments"]}
            for i, seg in enumerate(r["target_segments"]):
                raw = raw_by_id[seg["id"]]
                # support == RAW only: GOLD is the thing being taught, it cannot vouch for itself
                u = unsupported(seg["text"], raw, "")
                hits = {k: v for k, v in u.items() if (v if k != "percent" else v > 0)}
                if not hits:
                    continue
                bad_segments += 1
                bad_examples.add(r["sample_id"])
                for k in ("entities", "numbers", "document_codes", "clauses"):
                    tally[k] += len(u[k])
                tally["percent"] += u["percent"]
                findings.append({
                    "split": label, "sft_sample_id": r["sample_id"],
                    "segment_id": seg["id"],
                    "government_sample_id": r["government_sample_ids"][i],
                    "gold_source": r["gold_sources"][i],
                    "unsupported": {k: v for k, v in u.items() if v},
                    "severity": ("severe" if (u["clauses"] or u["document_codes"]) else
                                 "major" if (u["numbers"] or u["percent"]) else "minor"),
                    "RAW": raw, "GOLD": seg["text"],
                })
        per_file[label] = {
            "examples": len(rows),
            "examples_with_unsupported_target": len(bad_examples),
            "segments_total": sum(len(r["target_segments"]) for r in rows),
            "segments_with_unsupported_target": bad_segments,
            "unsupported_totals": dict(tally),
            "affected_example_ids": sorted(bad_examples),
        }

    report = {
        "question": "do the Government training targets contain content absent from their own RAW input?",
        "support_definition": "RAW only (a training GOLD cannot vouch for itself)",
        "detector": str(NB.relative_to(ROOT)),
        "per_split": per_file,
        "findings_by_gold_source": dict(Counter(f["gold_source"] for f in findings).most_common()),
        "findings_by_severity": dict(Counter(f["severity"] for f in findings).most_common()),
        "total_findings": len(findings),
        "findings": findings,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "findings"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
