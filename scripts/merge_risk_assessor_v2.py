#!/usr/bin/env python3
"""Merge the Workshop V2 labels and the synthetic Number/Date corpus into Risk Assessor V2.

The two halves answer different amounts of the label set, and the merge does NOT paper over
that. Workshop segments carry all six labels because a real DeepSeek output exists to measure
routing against. Synthetic samples carry five: `need_curator` is null, because there is no
Curator output for a sentence nobody spoke and inventing one would fabricate the measurement
this whole dataset exists to make honestly.

Consumers therefore get an explicit per-record `trainable_targets` list instead of a null
they have to guess about.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "Finetune/curator_finetune/data"
WORKSHOP = DATA / "risk_assessor_v2"
SYNTH = DATA / "risk_number_synthetic_v1"
OUT = DATA / "risk_assessor_v2"

RISK_KEYS = ("asr_risk", "technical_risk", "number_risk", "abnormal_risk")
ALL_KEYS = RISK_KEYS + ("needs_correction", "need_curator")


def jl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def norm_workshop(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "record_id": f"ws:{r['audio_job_id']}:{r['segment_id']}",
        "dataset": "workshop",
        "group_key": r["audio_job_id"],          # split unit: never split inside a job
        "source": "workshop",
        "register": "workshop_it_meeting",
        "number_category": None,
        "audio_job_id": r["audio_job_id"], "segment_id": r["segment_id"],
        "start_ms": r["start_ms"], "end_ms": r["end_ms"],
        "speaker_label": r.get("speaker_label"), "confidence": r.get("confidence"),
        "text_raw": r["text_raw"], "gold_text": r["gold_text"],
        "deepseek_cleaned": r["deepseek_cleaned"],
        "prev_raw": r.get("prev_raw", ""), "next_raw": r.get("next_raw", ""),
        "labels": {k: r["labels"][k] for k in ALL_KEYS},
        "trainable_targets": list(ALL_KEYS),
        "needs_correction_source": r["needs_correction_source"],
        "need_curator_source": r["need_curator_source"],
        "metrics": r.get("metrics"),
        "gold_tier": r["gold_tier"],
        "label_status": r["label_status"],
        "label_status_reasons": r["label_status_reasons"],
        "label_teacher": r.get("risk_label_teacher"),
    }


# If DeepSeek measurably repaired the CONTENT, then RAW had a content defect. Saying
# otherwise is self-contradictory, and the audit of the 74 needs_correction=NO /
# need_curator=YES records turned up exactly 3 such rows - all of them cases where the LLM
# arbitrator called a real word error ("yêu cần" -> "yêu cầu", a stutter, a hallucinated
# "phong hát") a filler difference. The measurement is right and overrides it.
CONSISTENCY_GAIN = 0.03


def enforce_consistency(r: dict[str, Any]) -> dict[str, Any]:
    m = r.get("metrics") or {}
    gain = m.get("deepseek_gain_wer")
    if (r["labels"]["needs_correction"] == "NO" and gain is not None
            and gain >= CONSISTENCY_GAIN):
        r = dict(r, labels=dict(r["labels"], needs_correction="YES"))
        r["needs_correction_source"] = "consistency:deepseek_repaired_content_so_raw_was_wrong"
        r["label_status_reasons"] = list(r["label_status_reasons"]) + [
            "consistency_fix_needs_correction_NO_to_YES"]
    return r


def norm_synth(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "record_id": f"syn:{r['sample_id']}",
        "dataset": "synthetic_number",
        # Whole TEMPLATES are held out, not random rows: the same sentence frame recurs in
        # dozens of samples, so a random split would test memorised frames.
        "group_key": f"synthetic:tpl{r.get('template_id')}",
        "source": r["source"],
        "register": r["register"],
        "number_category": r["number_category"],
        "template_id": r.get("template_id"),
        "audio_job_id": None, "segment_id": r["sample_id"],
        "start_ms": None, "end_ms": None,
        "speaker_label": None, "confidence": None,
        "text_raw": r["text_raw"], "gold_text": r["gold_text"],
        "deepseek_cleaned": None,
        "prev_raw": "", "next_raw": "",
        "labels": {k: r["labels"][k] for k in ALL_KEYS},
        # Only the targets synthetic data actually OBSERVES. asr_risk, technical_risk and
        # abnormal_risk are constants the generator wrote in, not measurements: every
        # sample is asr LOW because the words were never misheard, there was no audio.
        # Training on 8000 of those would drown the 731 real observations and collapse
        # those heads to "always LOW". need_curator has no DeepSeek output to measure.
        "trainable_targets": ["number_risk", "needs_correction"],
        "needs_correction_source": r["needs_correction_source"],
        "need_curator_source": r["need_curator_source"],
        "metrics": None,
        "gold_tier": r["gold_tier"],
        "label_status": r["label_status"],
        "label_status_reasons": r["label_status_reasons"],
        "label_teacher": r["label_teacher"],
        "spoken_form": r.get("spoken_form"), "written_form": r.get("written_form"),
        "numeral_parser_check": r.get("numeral_parser_check"),
        "tags": r.get("tags", []),
    }


def dist(rows, key, pool=None):
    return dict(Counter(r["labels"][key] for r in (pool if pool is not None else rows)
                        if r["labels"][key] is not None))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--synthetic-cap", type=int, default=None,
                    help="limit synthetic rows (default: use all)")
    a = ap.parse_args()

    ws = [enforce_consistency(norm_workshop(r)) for r in
          jl(WORKSHOP / "risk_labels.jsonl") + jl(WORKSHOP / "review_queue.jsonl")]
    syn_raw = jl(SYNTH / "number_samples.jsonl")
    if a.synthetic_cap:
        syn_raw = syn_raw[: a.synthetic_cap]
    syn = [norm_synth(r) for r in syn_raw]
    rows = ws + syn
    if len({r["record_id"] for r in rows}) != len(rows):
        raise SystemExit("STOP: duplicate record_id after merge")

    acc = [r for r in rows if r["label_status"] == "ACCEPTED"]
    ws_acc = [r for r in ws if r["label_status"] == "ACCEPTED"]
    curable = [r for r in rows if r["labels"]["need_curator"] is not None]

    def shortcut(pool):
        c = Counter((r["labels"]["asr_risk"], r["labels"]["need_curator"]) for r in pool
                    if r["labels"]["need_curator"] is not None)
        out = {}
        for a_, b_ in sorted(c):
            tot = sum(v for (x, _), v in c.items() if x == a_)
            out[f"asr {a_} -> curator {b_}"] = f"{c[(a_, b_)]} ({c[(a_, b_)]/tot:.0%} of asr {a_})"
        return out

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "risk_assessor_v2.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8")
    (OUT / "risk_assessor_v2_accepted.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in acc),
        encoding="utf-8")

    summary = {
        "total": len(rows), "workshop": len(ws), "synthetic": len(syn),
        "accepted": len(acc), "review": len(rows) - len(acc),
        "label_distribution_all": {k: dist(rows, k) for k in ALL_KEYS},
        "label_distribution_accepted": {k: dist(acc, k) for k in ALL_KEYS},
        "workshop_accepted_only": {k: dist(ws_acc, k) for k in ALL_KEYS},
        "need_curator_coverage": {
            "records_with_need_curator": len(curable),
            "records_without": len(rows) - len(curable),
            "reason_without": "synthetic text has no DeepSeek Curator output to measure against"},
        "number_risk_before_after": {
            "v1_workshop_accepted": {"LOW": 463, "MEDIUM": 7, "HIGH": 1},
            "v2_merged_accepted": dist(acc, "number_risk")},
        "shortcut_check_asr_vs_need_curator": shortcut(rows),
        "cross_tab_needs_correction_x_need_curator": {
            f"correction {x} / curator {y}": n for (x, y), n in sorted(
                Counter((r["labels"]["needs_correction"], r["labels"]["need_curator"])
                        for r in curable).items())},
        "by_dataset": dict(Counter(r["dataset"] for r in rows)),
        "by_register": dict(Counter(r["register"] for r in rows)),
        "group_keys": len({r["group_key"] for r in rows}),
    }

    files = {}
    for p in sorted(OUT.rglob("*")):
        if p.is_file() and p.name != "manifest.json":
            files[str(p.relative_to(OUT))] = hashlib.sha256(p.read_bytes()).hexdigest()

    manifest = {
        "version": "risk_assessor_v2",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "Training data for a Qwen ASR Risk Assessor. NO model was fine-tuned.",
        "targets": {
            "asr_risk / technical_risk / number_risk / abnormal_risk": "LOW|MEDIUM|HIGH",
            "needs_correction": "YES|NO — does RAW need fixing at all? RAW vs GOLD only; "
                                "the DeepSeek output is not consulted for this target.",
            "need_curator": "YES|NO — is calling the CURRENT DeepSeek Curator better than "
                            "keeping RAW? Measured from RAW vs GOLD against DEEPSEEK vs GOLD, "
                            "on content AND punctuation. null on synthetic records."},
        "what_changed_from_v1": [
            "V1 collapsed need_curator onto asr_risk (asr LOW -> NO 268/286, asr HIGH -> "
            "YES 286/288). The cause was metric blindness: routing was decided from one "
            "normalised WER gain, and the evaluator strips punctuation, so 527 of 720 "
            "DeepSeek outputs scored exactly 0.0 gain when only 62 truly gained nothing.",
            "V2 adds needs_correction as a separate target so 'RAW is broken' and 'this "
            "Curator fixes it' are no longer the same question.",
            "V2 decides routing from content AND structure metrics, with DeepSeek used only "
            "as a secondary judge on genuinely ambiguous cases.",
            "V2 adds 8000 synthetic Number/Date samples because Workshop held exactly 1 "
            "number_risk HIGH in its accepted pool."],
        "sources": {
            "workshop": "risk_assessor_v1 segments relabelled; Gold = audio-verified "
                        "teacher_cleaned from workshop_openai_v1 (OpenAI gpt-audio-1.5 / "
                        "Gemini). NOT workshop_gemini/gemini_cleaned, which is Deepgram-"
                        "contaminated.",
            "synthetic_number": "risk_number_synthetic_v1, deterministic generator, "
                                "round-tripped through src/services/vi_numerals."},
        "split_safety": {
            "random_split_performed": False,
            "split_key": "group_key",
            "note": "Workshop group_key is audio_job_id: split by whole job, never inside "
                    "one. Synthetic group_key is the number category. Nothing is pre-split.",
            "government_frozen_benchmark_included": False},
        "gold_unmodified": True,
        "no_fine_tuning_performed": True,
        "counts": summary,
        "sha256": files,
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
