#!/usr/bin/env python3
"""Assemble the frozen Government BenchmarkV1 (77) into router-inference shape.

Reads ONLY existing frozen artifacts. Writes a new package; the benchmark itself is
never modified. DeepSeek outputs are reused from the earlier router benchmark run,
so this makes zero new API calls.
"""
from __future__ import annotations
import ast, hashlib, json, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "Finetune/RiskAssessor/datasets/eval/government_benchmark_v1.jsonl"
CANON = ROOT / "Finetune/RiskAssessor/datasets/router_calibration/final_canonical_with_confidence.jsonl"
DS = ROOT / "Finetune/_archive/curator/runs/curator_router_benchmark_v1/system_1_deepseek_outputs.jsonl"
PKG = ROOT / "Finetune/_shared/kaggle_packages/risk_assessor_govbench_input"


def lit(v):
    return v if not isinstance(v, str) else ast.literal_eval(v)


def main():
    bench = {json.loads(l)["sample_id"]: json.loads(l) for l in open(BENCH, encoding="utf-8")}
    canon = [json.loads(l) for l in open(CANON, encoding="utf-8")]
    dsout = {json.loads(l)["sample_id"]: json.loads(l) for l in open(DS, encoding="utf-8")}

    segs = []
    for blk in canon:
        sid, src = blk["sample_id"], blk["source_id"]
        ds_map = {}
        if sid in dsout:
            ds_map = {k: v for k, v in lit(dsout[sid]["final"]).items()}
        gold_map = {g["id"]: g["text"] for g in lit(blk["gold"])}
        for s in lit(blk["segments"]):
            segs.append({
                "block_sample_id": sid, "seg_id": s["id"], "source_id": src,
                "start_ms": s.get("start_ms"), "end_ms": s.get("end_ms"),
                "confidence": s.get("confidence"), "text_raw": s.get("text_raw"),
                "gold_text": gold_map.get(s["id"]),
                "deepseek_cleaned": ds_map.get(s["id"]),
            })
    # production-shaped neighbours: adjacent segments within the same source event
    segs.sort(key=lambda r: (r["source_id"], r["start_ms"] if r["start_ms"] is not None else 0))
    for i, r in enumerate(segs):
        prev_ok = i > 0 and segs[i - 1]["source_id"] == r["source_id"]
        next_ok = i + 1 < len(segs) and segs[i + 1]["source_id"] == r["source_id"]
        r["prev_raw"] = segs[i - 1]["text_raw"] if prev_ok else None
        r["next_raw"] = segs[i + 1]["text_raw"] if next_ok else None
        r["record_id"] = f"govbench:{r['source_id']}:{r['seg_id']}"

    miss = [r["record_id"] for r in segs if not r["gold_text"] or not r["deepseek_cleaned"]]
    print(f"segments assembled: {len(segs)}   missing gold/deepseek: {len(miss)}")
    if miss[:5]:
        print("  e.g.", miss[:5])
    # cross-check against the frozen benchmark's own row count
    print(f"frozen benchmark rows: {len(bench)}")

    if PKG.exists():
        shutil.rmtree(PKG)
    (PKG / "data").mkdir(parents=True)
    out = PKG / "data" / "gov_benchmark_77.jsonl"
    with open(out, "w", encoding="utf-8") as fh:
        for r in segs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    shutil.copy2(ROOT / "scripts/risk_assessor_model.py", PKG / "data" / "risk_assessor_model.py")
    (PKG / "dataset-metadata.json").write_text(json.dumps({
        "title": "Risk Assessor GovBench 77", "id": "PLACEHOLDER/risk-assessor-govbench-77",
        "licenses": [{"name": "CC-BY-4.0"}], "isPrivate": True}, indent=2) + "\n")
    print("sha256:", hashlib.sha256(out.read_bytes()).hexdigest())
    print("wrote", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
