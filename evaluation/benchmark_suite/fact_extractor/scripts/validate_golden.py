#!/usr/bin/env python3
import json
import sys
from pathlib import Path

p = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("fact_extractor_golden_v2_closed_world.jsonl")
allowed = {"decision", "commitment", "open_question", "risk", "info"}
errs = []
meetings = facts = segments = 0
for ln, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
    if not line.strip():
        continue
    r = json.loads(line)
    meetings += 1
    if r.get("schema_version") != "fact_extractor_golden_v2":
        errs.append(f"line {ln}: schema")
    if not r.get("evaluation", {}).get("completeness_reviewed"):
        errs.append(f"line {ln}: completeness false")
    segmap = {}
    for b in r.get("blocks", []):
        for s in b.get("segments", []):
            segmap[s["id"]] = s.get("text_cleaned") or s.get("text_raw") or ""
            segments += 1
    ids = set()
    for gf in r.get("gold_facts", []):
        facts += 1
        gid = gf.get("gold_fact_id")
        if gid in ids:
            errs.append(f"line {ln}: duplicate {gid}")
        ids.add(gid)
        f = gf.get("fact", {})
        if f.get("type") not in allowed:
            errs.append(f"line {ln}/{gid}: bad type")
        ev = f.get("evidence") or []
        if not ev:
            errs.append(f"line {ln}/{gid}: no evidence")
        for e in ev:
            sid = e.get("segment_id")
            q = e.get("quote", "")
            if sid not in segmap:
                errs.append(f"line {ln}/{gid}: missing {sid}")
            elif q != segmap[sid]:
                errs.append(f"line {ln}/{gid}: quote not exact full utterance {sid}")
print(f"meetings={meetings} segments={segments} facts={facts} errors={len(errs)}")
for e in errs[:100]:
    print(" -", e)
raise SystemExit(1 if errs else 0)
