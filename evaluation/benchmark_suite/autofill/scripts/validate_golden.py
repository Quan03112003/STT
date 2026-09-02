#!/usr/bin/env python3
import hashlib
import json
import sys
from pathlib import Path

from docx import Document

if len(sys.argv) != 3:
    print("Usage: validate_autofill_golden.py dataset.jsonl package_root")
    raise SystemExit(2)

dataset = Path(sys.argv[1])
root = Path(sys.argv[2])
errs = []
recn = fieldn = 0


def sha256(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1024 * 1024), b""):
            h.update(c)
    return h.hexdigest()


for ln, line in enumerate(dataset.read_text(encoding="utf-8").splitlines(), 1):
    if not line.strip():
        continue
    recn += 1
    try:
        r = json.loads(line)
    except Exception as e:
        errs.append(f"line {ln}: bad JSON: {e}")
        continue
    if r.get("schema_version") != "minutes_autofill_golden_v1":
        errs.append(f"line {ln}: bad schema_version")
    t = r.get("template", {})
    p = root / t.get("source_file", "")
    if not p.exists():
        errs.append(f"line {ln}: template missing {p}")
        continue
    if sha256(p) != t.get("source_sha256"):
        errs.append(f"line {ln}: template sha mismatch")
    doc = Document(p)
    full = (
        "\n".join(x.text for x in doc.paragraphs)
        + "\n"
        + "\n".join(c.text for tab in doc.tables for row in tab.rows for c in row.cells)
    )
    facts = {f["gold_fact_id"] for f in r.get("meeting", {}).get("gold_facts", [])}
    segs = {s["segment_id"] for b in r.get("meeting", {}).get("blocks", []) for s in b.get("segments", [])}
    for gf in r.get("gold_fields", []):
        fieldn += 1
        exp = gf["expected"]
        rr = exp["resolver_result"]
        ff = exp["filled_field"]
        expected = "EMPTY" if ff["value"] is None else ("REVIEW" if ff["needs_review"] else "AUTO_FILL")
        if ff["action"] != expected:
            errs.append(f"line {ln}/{gf['gold_field_id']}: action inconsistent")
        if rr["value"] != ff["value"]:
            errs.append(f"line {ln}/{gf['gold_field_id']}: resolver/final value mismatch")
        for fid in ff.get("source_gold_fact_ids", []):
            if fid not in facts:
                errs.append(f"line {ln}/{gf['gold_field_id']}: missing source fact {fid}")
        for sid in ff.get("source_segment_ids", []):
            if sid not in segs:
                errs.append(f"line {ln}/{gf['gold_field_id']}: missing source segment {sid}")
        a = gf.get("anchor", {})
        if a.get("kind") == "jinja_variable":
            token = "{{" + a["field_key"] + "}}"
            if token not in full:
                errs.append(f"line {ln}/{gf['gold_field_id']}: jinja token absent {token}")
        elif a.get("kind") == "paragraph_label":
            idx = a.get("paragraph_index")
            if (
                not isinstance(idx, int)
                or idx >= len(doc.paragraphs)
                or a.get("label", "") not in doc.paragraphs[idx].text
            ):
                errs.append(f"line {ln}/{gf['gold_field_id']}: paragraph anchor invalid")
        elif a.get("kind") == "table_cell":
            ti, ri, ci = a.get("table_index"), a.get("row"), a.get("col")
            try:
                _ = doc.tables[ti].cell(ri, ci).text
            except Exception:
                errs.append(f"line {ln}/{gf['gold_field_id']}: table anchor invalid")

print(f"records={recn} fields={fieldn} errors={len(errs)}")
for e in errs[:100]:
    print(" -", e)
raise SystemExit(1 if errs else 0)
