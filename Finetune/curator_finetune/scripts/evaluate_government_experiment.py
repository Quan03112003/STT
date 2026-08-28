#!/usr/bin/env python3
"""Independently re-derive the model-selection verdict from a completed experiment.

The notebook already computes model_selection.json inside the kernel. This script recomputes
the same verdict LOCALLY from the raw metric artifacts and then compares. Two independent
implementations of the same gate logic means a bug in the in-kernel version shows up as a
disagreement instead of silently shipping a hallucinating adapter.

Ranking follows spec S26: safety strictly outranks score.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

FALLBACK_SHA = "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8"
REPAIR_SHA = "9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574"
IT_TOLERANCE = 0.05
PUBLIC_TOLERANCE = 0.05


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def find(root: Path, name: str) -> Path | None:
    hits = sorted(p for p in root.rglob(name) if p.is_file())
    return hits[0] if hits else None


def rj(root: Path, name: str):
    p = find(root, name)
    return json.loads(p.read_text(encoding="utf-8")) if p else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--experiment", required=True)
    a = ap.parse_args()
    root = Path(a.run_dir)

    art = {n: rj(root, n) for n in (
        "final_report.json", "model_selection.json", "structural_metrics.json",
        "hallucination_metrics.json", "government_metrics.json",
        "government_dev_metrics.json", "it_metrics.json", "public_metrics.json",
        "fallback_metrics.json", "training_config.json", "artifact_hashes.json")}
    missing = [k for k, v in art.items() if v is None]

    out = {"experiment": a.experiment, "run_dir": str(root),
           "missing_artifacts": missing, "verdict": None}
    if missing:
        out["blocker"] = f"cannot judge: missing {missing}"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 2

    hal = art["hallucination_metrics.json"]
    struct = art["structural_metrics.json"]
    gov = art["government_metrics.json"]
    dev = art["government_dev_metrics.json"]
    it = art["it_metrics.json"]
    pub = art["public_metrics.json"]
    tc = art["training_config.json"]

    hp = hal["government_primary"]["new"]
    hd = hal.get("government_dev", {}).get("new", {})
    sp = struct["government_primary"]["new"]

    # ---- lineage: this experiment must have continued checkpoint-22, not Repair V1 ----
    adapter = find(root, "adapter_model.safetensors")
    lineage = {
        "started_from_checkpoint22": tc.get("starting_adapter_sha256") == FALLBACK_SHA,
        "repair_v1_not_used": REPAIR_SHA not in json.dumps(tc),
        "adapter_actually_changed": tc.get("new_adapter_sha256") not in (None, FALLBACK_SHA),
        "one_lora_only": tc.get("one_lora_only") is True,
        "not_merged_into_base": tc.get("adapter_merged_into_base") is False,
        "downloaded_adapter_sha_matches": (
            adapter is not None and sha(adapter) == tc.get("new_adapter_sha256")),
    }

    # ---- S15 hard gates: any failure => not deployable, regardless of WER ----
    hard = {
        "segment_count_100pct": sp["segment_count_match_rate"] == 1.0,
        "segment_id_100pct": sp["segment_id_match_rate"] == 1.0,
        "segment_order_100pct": sp["segment_order_match_rate"] == 1.0,
        "severe_hallucinations_zero": hp["severe_hallucinations"] == 0,
        "unsupported_entities_zero": hp["unsupported_entity_insertions"] == 0,
        "unsupported_numbers_or_codes_zero": hp["unsupported_number_or_code_insertions"] == 0,
        "unsupported_clauses_zero": hp["unsupported_clause_insertions"] == 0,
        "json_recoverable_100pct": gov["PRIMARY"]["new"]["recoverable_json_rate"] == 1.0,
        **{f"lineage_{k}": v for k, v in lineage.items()},
    }
    hard_failed = [k for k, v in hard.items() if not v]

    d_dev_wer = dev["new"]["WER"] - dev["fallback"]["WER"]
    d_bench_wer = gov["PRIMARY"]["new"]["WER"] - gov["PRIMARY"]["fallback"]["WER"]
    d_it_wer = it["IT_WORKSHOP"]["new"]["WER"] - it["IT_WORKSHOP"]["fallback"]["WER"]
    d_pub_wer = pub["new"]["WER"] - pub["fallback"]["WER"]

    quality = {
        "dev_improved": d_dev_wer < 0,
        "benchmark_primary_improved": d_bench_wer < 0,
        "better_than_raw": gov["PRIMARY"]["new"]["WER"] <= gov["PRIMARY"]["new"]["raw_WER"],
        "it_within_tolerance": d_it_wer <= IT_TOLERANCE,
        "public_within_tolerance": d_pub_wer <= PUBLIC_TOLERANCE,
        "dev_severe_zero": hd.get("severe_hallucinations", 0) == 0,
    }

    # essentially-flat = under half a WER point either way on both dev and benchmark
    flat = abs(d_dev_wer) < 0.005 and abs(d_bench_wer) < 0.005

    if hard_failed:
        verdict, why = "REJECT_KEEP_FALLBACK", [
            f"Hard gate(s) failed: {hard_failed}. Safety outranks score (S26); a lower WER "
            "never excuses a hallucination or a structural break."]
        next_action = "diagnose before any epoch increase (S21)"
    elif not (quality["dev_improved"] or quality["benchmark_primary_improved"]):
        if flat:
            verdict, why = "UNDERFIT_SAFE", [
                "All safety gates green but Government DEV and benchmark are essentially flat; "
                f"only {tc.get('actual_steps')} optimizer steps were taken."]
            next_action = "V2 authorized (S19): same fallback, same dataset, same LR, 2 epochs"
        else:
            verdict, why = "REJECT_KEEP_FALLBACK", [
                "Government did not improve and the change is not merely small."]
            next_action = "diagnose (S21); do not add epochs blindly"
    elif not quality["it_within_tolerance"] or not quality["public_within_tolerance"]:
        verdict, why = "CURATOR_GOV_SPECIALIZED", [
            "Government improved with all safety gates green, but legacy regression exceeds "
            "tolerance, so this must not replace the universal fallback (S27)."]
        next_action = "keep checkpoint-22 for IT/general; route Government traffic separately"
    else:
        verdict, why = "UNIVERSAL_REPLACEMENT_CANDIDATE", [
            "Government improved, structure is 100%, zero unsupported insertions, and legacy "
            "IT/public stay within tolerance."]
        next_action = "stop training (S41); recommend to user, do not deploy (S28)"

    why += [
        f"DEV WER {dev['fallback']['WER']:.4f} -> {dev['new']['WER']:.4f} ({d_dev_wer:+.4f})",
        f"BENCH PRIMARY WER {gov['PRIMARY']['fallback']['WER']:.4f} -> "
        f"{gov['PRIMARY']['new']['WER']:.4f} ({d_bench_wer:+.4f})",
        f"IT WER {it['IT_WORKSHOP']['fallback']['WER']:.4f} -> "
        f"{it['IT_WORKSHOP']['new']['WER']:.4f} ({d_it_wer:+.4f})",
        f"PUBLIC WER {pub['fallback']['WER']:.4f} -> {pub['new']['WER']:.4f} ({d_pub_wer:+.4f})",
    ]

    kernel_verdict = art["model_selection.json"].get("model_selection")
    agree_map = {"UNIVERSAL_REPLACEMENT_CANDIDATE": "ACCEPT_GOVERNMENT_V1",
                 "CURATOR_GOV_SPECIALIZED": "RESEARCH_ONLY",
                 "REJECT_KEEP_FALLBACK": "REJECT_KEEP_FALLBACK",
                 "UNDERFIT_SAFE": "REJECT_KEEP_FALLBACK"}
    out.update({
        "verdict": verdict, "why": why, "next_action": next_action,
        "hard_gates": hard, "hard_gates_failed": hard_failed, "quality_gates": quality,
        "deltas": {"dev_WER": d_dev_wer, "benchmark_primary_WER": d_bench_wer,
                   "it_WER": d_it_wer, "public_WER": d_pub_wer},
        "essentially_flat": flat,
        "optimizer_steps": tc.get("actual_steps"),
        "loss": {k: art["final_report.json"]["training"].get(k)
                 for k in ("initial_loss", "final_loss", "min_loss")},
        "in_kernel_verdict": kernel_verdict,
        "verdicts_agree": agree_map.get(verdict) == kernel_verdict,
        "adapter_sha": tc.get("new_adapter_sha256"),
    })
    dest = Path("Finetune/curator_finetune/runs") / a.experiment / "local_verdict.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
