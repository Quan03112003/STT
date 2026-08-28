#!/usr/bin/env python3
"""STEP 13-15: score RAW / DeepSeek / Qwen-All / Routed-Qwen on the frozen Government benchmark.

T is READ from the frozen manifest and never recomputed here. Nothing in this script can
change the threshold, which is the mechanical version of "do not tune on the benchmark".

Every system is scored by the same extracted-verbatim evaluator and gated by the same
production guard, so the only thing that differs between columns is the architecture.
MODEL-ONLY and MODEL+GUARD are both reported: without that split "the model got better" and
"the guard reverted the damage" are indistinguishable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import curator_router_sim as S  # noqa: E402
import router_eval_core as E  # noqa: E402

OUT = ROOT / "Finetune/curator_finetune/runs/curator_router_benchmark_v1"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def attach_deepseek(blocks: list[dict], ds_path: Path) -> list[dict]:
    """Re-express the cached DeepSeek reply as the same JSON envelope every system uses."""
    ds = {r["sample_id"]: r["ordered"]
          for r in (json.loads(l) for l in ds_path.read_text(encoding="utf-8").splitlines() if l.strip())}
    for b in blocks:
        pairs = ds.get(b["sample_id"], [])
        b["deepseek_output"] = json.dumps(
            {"segments": [{"id": i, "text": t} for i, t in pairs]}, ensure_ascii=False)
    return blocks


def strip_audit(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "_audit"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidates", type=Path, required=True)
    ap.add_argument("--deepseek", type=Path, required=True)
    ap.add_argument("--workshop-candidates", type=Path, default=None)
    a = ap.parse_args()

    frozen = json.loads((OUT / "confidence_threshold.json").read_text(encoding="utf-8"))
    T = frozen["threshold"]
    assert frozen["verdict"] == "ROUTE" and isinstance(T, float)
    assert frozen["benchmark_touched_during_calibration"] is False

    blocks = [json.loads(l) for l in a.candidates.read_text(encoding="utf-8").splitlines() if l.strip()]
    blocks = attach_deepseek(blocks, a.deepseek)

    systems = {
        "SYSTEM_0_RAW": S.run_system(blocks, S.ROUTE_NONE, name="RAW"),
        "SYSTEM_1_DEEPSEEK": S.run_system(blocks, S.ROUTE_ALL, key="deepseek_output",
                                          name="DeepSeek+guard"),
        "SYSTEM_2_QWEN_ALL": S.run_system(blocks, S.ROUTE_ALL, name="Qwen-all+guard"),
        "SYSTEM_3_ROUTED_QWEN": S.run_system(blocks, T, name=f"Routed-Qwen T={T}"),
    }
    model_only = {
        "SYSTEM_1_DEEPSEEK": S.run_system(blocks, S.ROUTE_ALL, key="deepseek_output",
                                          use_guard=False, name="DeepSeek model-only"),
        "SYSTEM_2_QWEN_ALL": S.run_system(blocks, S.ROUTE_ALL, use_guard=False,
                                          name="Qwen-all model-only"),
        "SYSTEM_3_ROUTED_QWEN": S.run_system(blocks, T, use_guard=False,
                                             name="Routed-Qwen model-only"),
    }

    scored = {k: S.score(v) for k, v in systems.items()}
    scored_mo = {k: S.score(v) for k, v in model_only.items()}

    # improved / regressed / unchanged, measured per SEGMENT against RAW
    raw_by = {(r["sample_id"], sid): t
              for r in systems["SYSTEM_0_RAW"].records for sid, t in r["final_by_id"].items()}
    gold_by = {(r["sample_id"], g["id"]): g["text"]
               for r in systems["SYSTEM_0_RAW"].records for g in r["gold_segments"]}
    for name, res in systems.items():
        c = Counter()
        for r in res.records:
            for sid, t in r["final_by_id"].items():
                k = (r["sample_id"], sid)
                g = gold_by[k]
                d = E.rate([g], [t]) - E.rate([g], [raw_by[k]])
                c["improved" if d < -1e-9 else "regressed" if d > 1e-9 else "unchanged"] += 1
        scored[name]["vs_raw"] = dict(c)

    # per-event breakdown (no per-event tuning: the same frozen T is applied throughout)
    per_domain: dict[str, dict] = {}
    for src in sorted({b["source_id"] for b in blocks}):
        sub = [b for b in blocks if b["source_id"] == src]
        per_domain[src] = {"segments": sum(len(b["segments"]) for b in sub)}
        for name, thr, key in (("SYSTEM_0_RAW", S.ROUTE_NONE, "qwen_output"),
                               ("SYSTEM_1_DEEPSEEK", S.ROUTE_ALL, "deepseek_output"),
                               ("SYSTEM_2_QWEN_ALL", S.ROUTE_ALL, "qwen_output"),
                               ("SYSTEM_3_ROUTED_QWEN", T, "qwen_output")):
            s = S.score(S.run_system(sub, thr, key=key))
            per_domain[src][name] = {
                "wer": s["wer"], "cer": s["cer"], "severe": s["severe"],
                "unsupported_entities": s["unsupported_entities"],
                "unsupported_numbers_or_codes": s["unsupported_numbers_or_codes"],
                "routed_pct": s["router"]["routed_pct"],
                "guard_rejected": s["router"]["guard_rejected"]}

    workshop = None
    if a.workshop_candidates and a.workshop_candidates.is_file():
        wb = [json.loads(l) for l in
              a.workshop_candidates.read_text(encoding="utf-8").splitlines() if l.strip()]
        wraw, wrout = S.score(S.run_system(wb, S.ROUTE_NONE)), S.score(S.run_system(wb, T))
        wd = S.per_segment_delta(wb)
        cls = Counter(S.classify(x["delta_model"]) for x in wd)
        confs = [x["confidence"] for x in wd]
        workshop = {
            "role": "DIAGNOSTIC ONLY - one audio_job, cannot support an independent split; "
                    "T was frozen from Government DEV before this was computed and is unchanged",
            "segments": len(wd), "blocks": len(wb),
            "confidence_is": "REAL production Segment.confidence (diarization turn), not reconstructed",
            "confidence_min": round(min(confs), 4), "confidence_median": round(sorted(confs)[len(confs)//2], 4),
            "confidence_mean": round(sum(confs)/len(confs), 4),
            "routed_pct_at_frozen_T": wrout["router"]["routed_pct"],
            "routed_segments": wrout["router"]["routed"],
            "guard_accepted": wrout["router"]["guard_accepted"],
            "guard_rejected": wrout["router"]["guard_rejected"],
            "raw_wer": wraw["wer"], "routed_wer": wrout["wer"],
            "raw_severe": wraw["severe"], "routed_severe": wrout["severe"],
            "qwen_win": cls["QWEN_WIN"], "qwen_regression": cls["QWEN_REGRESSION"],
            "qwen_tie": cls["QWEN_TIE"],
            "gold_mapping": "valid: text_raw -> teacher_cleaned (OpenAI/Gemini audio teacher + human audit_v2)",
        }
        (OUT / "workshop_diagnostic.json").write_text(
            json.dumps(workshop, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    for name, res in systems.items():
        (OUT / f"{name.lower()}_outputs.jsonl").write_text(
            "".join(json.dumps({"sample_id": r["sample_id"], "source_id": r["source_id"],
                                "routed_ids": r["routed_ids"], "final": r["final_by_id"]},
                               ensure_ascii=False, sort_keys=True) + "\n" for r in res.records),
            encoding="utf-8")
        (OUT / f"{name.lower()}_metrics.json").write_text(
            json.dumps(strip_audit(scored[name]), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")

    comparison = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "phase": "Phase 1 - GOVERNMENT DOMAIN ONLY",
        "scope_limitation": (
            "Workshop/IT and FLEURS lack production confidence coverage, so this is a "
            "GOVERNMENT-DOMAIN architecture verdict, NOT a universal Curator verdict."),
        "frozen_threshold": T,
        "threshold_frozen_before_benchmark": True,
        "threshold_manifest_sha256": sha(OUT / "confidence_threshold.json"),
        "benchmark": {
            "name": "Government Benchmark V1 (frozen)",
            "blocks": len(blocks), "segments": sum(len(b["segments"]) for b in blocks),
            "sources": sorted({b["source_id"] for b in blocks}),
            "sha256": sha(ROOT / "Finetune/curator_finetune/data/government_v1/benchmark_v1/government_benchmark_v1.jsonl"),
        },
        "model_plus_guard": {k: strip_audit(v) for k, v in scored.items()},
        "model_only": {k: strip_audit(v) for k, v in scored_mo.items()},
        "per_source": per_domain,
        "workshop_diagnostic": workshop,
    }
    (OUT / "benchmark_comparison.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    hdr = f"{'metric':<30s}" + "".join(f"{n:>16s}" for n in
                                       ("RAW", "DeepSeek", "Qwen-all", "Routed-Qwen"))
    print(hdr); print("-" * len(hdr))
    keys = [("wer", "WER"), ("cer", "CER"), ("segment_exact_match_rate", "exact match"),
            ("severe", "severe"), ("major", "major"),
            ("unsupported_entities", "unsupported entity"),
            ("unsupported_numbers_or_codes", "unsupported number/code"),
            ("unsupported_clauses", "unsupported clause")]
    order = ["SYSTEM_0_RAW", "SYSTEM_1_DEEPSEEK", "SYSTEM_2_QWEN_ALL", "SYSTEM_3_ROUTED_QWEN"]
    for k, label in keys:
        print(f"{label:<30s}" + "".join(f"{scored[n][k]:>16}" for n in order))
    print(f"{'structure all_three':<30s}" +
          "".join(f"{scored[n]['structure']['all_three']:>16}" for n in order))
    for k in ("improved", "regressed", "unchanged"):
        print(f"{k + ' vs RAW':<30s}" + "".join(f"{scored[n]['vs_raw'].get(k, 0):>16}" for n in order))
    for k, label in (("routed_pct", "route %"), ("guard_rejected", "guard rejects"),
                     ("batch_structure_failures", "batch struct failures")):
        print(f"{label:<30s}" + "".join(f"{scored[n]['router'][k]:>16}" for n in order))
    print("\nwrote benchmark_comparison.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
