#!/usr/bin/env python3
"""Assemble and push the PRIVATE Kaggle dataset for Risk Assessor V2.

Text only. No audio, no adapters, no credentials. The package is swept for secrets before
anything leaves the machine, and the sweep failing blocks the push.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "Finetune/_shared/corpus"
V2 = DATA / "risk_assessor_v2"
SYNTH = DATA / "risk_number_synthetic_v1"
PKG = ROOT / "Finetune/_shared/kaggle_packages/risk_assessor_v2_input"

SLUG = "khiemkk/risk-assessor-v2"
TITLE = "Risk Assessor V2 (Workshop + Synthetic Number)"

FORBIDDEN_EXT = (".env", ".flac", ".wav", ".mp3", ".m4a", ".pt", ".bin", ".ckpt",
                 ".safetensors", ".pem", ".key")
# Patterns for credentials that must never reach an external service.
SECRET_PATTERNS = [
    # Anchored so a hyphenated slug ("risk-assessor-v2-1-train") cannot look like a key:
    # real tokens are a long unbroken alphanumeric run, never hyphen-separated words.
    r"(?<![A-Za-z0-9-])sk-(?:proj-|or-v1-)?[A-Za-z0-9]{20,}",
    r"AIzaSy[A-Za-z0-9_\-]{20,}", r"hf_[A-Za-z0-9]{20,}", r"KAGGLE_KEY",
    r"kaggle\.json", r"postgres(?:ql)?://[^\s\"']+", r"AKIA[0-9A-Z]{16}",
    r"ghp_[A-Za-z0-9]{20,}", r"xox[baprs]-[A-Za-z0-9-]{10,}",
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    assert sha(src) == sha(dst), f"copy mismatch {src}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slug", default=SLUG)
    ap.add_argument("--no-push", action="store_true")
    a = ap.parse_args()

    for need in (V2 / "risk_assessor_v2.jsonl", V2 / "manifest.json",
                 SYNTH / "number_samples.jsonl"):
        if not need.is_file():
            print(f"STOP: missing {need}")
            return 2

    if PKG.exists():
        shutil.rmtree(PKG)

    for name in ("risk_assessor_v2.jsonl", "risk_assessor_v2_accepted.jsonl",
                 "risk_labels.jsonl", "review_queue.jsonl", "summary_workshop.json",
                 "manifest.json", "labeling_report_v2.md"):
        src = V2 / name
        if src.is_file():
            copy(src, PKG / "risk_assessor_v2" / name)
    for name in ("number_samples.jsonl", "manifest.json"):
        copy(SYNTH / name, PKG / "risk_number_synthetic_v1" / name)
    for name in ("build_risk_assessor_v2.py", "build_risk_number_synthetic_v1.py",
                 "merge_risk_assessor_v2.py", "risk_metrics.py", "vi_number_speech.py",
                 "audit_risk_metric_distribution.py"):
        copy(ROOT / "scripts" / name, PKG / "builders" / name)

    (PKG / "dataset-metadata.json").write_text(json.dumps({
        "title": TITLE, "id": a.slug,
        "licenses": [{"name": "CC-BY-4.0"}], "isPrivate": True,
    }, indent=2) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ safety sweep
    bad_ext = [str(p.relative_to(PKG)) for p in PKG.rglob("*")
               if p.is_file() and p.name.lower().endswith(FORBIDDEN_EXT)]
    secrets = []
    for p in PKG.rglob("*"):
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for pat in SECRET_PATTERNS:
            if re.search(pat, text):
                secrets.append(f"{p.relative_to(PKG)}: /{pat}/")
    if bad_ext or secrets:
        print(json.dumps({"STOP": "package failed the safety sweep",
                          "forbidden_files": bad_ext, "secret_matches": secrets}, indent=2))
        return 1

    files = sorted(p for p in PKG.rglob("*")
                   if p.is_file() and p.name != "dataset-metadata.json")
    total = sum(p.stat().st_size for p in files)
    (PKG / "package_manifest.json").write_text(json.dumps({
        "package": PKG.name, "kaggle_slug": a.slug, "is_private": True,
        "files": len(files), "total_bytes": total, "total_mb": round(total / 2**20, 2),
        "forbidden_files": [], "secret_matches": [],
        "contains_audio": False, "contains_model_weights": False,
        "contains_frozen_government_benchmark": False,
        "sha256": {str(p.relative_to(PKG)): sha(p) for p in files},
    }, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"package ready: {len(files)} files, {total/2**20:.2f} MB, sweep clean")
    if a.no_push:
        return 0

    listed = subprocess.run(["kaggle", "datasets", "list", "-m", "-s",
                             a.slug.split("/")[1]], capture_output=True, text=True)
    exists = a.slug in (listed.stdout or "")
    cmd = (["kaggle", "datasets", "version", "-p", str(PKG), "-m",
            "Risk Assessor V2: needs_correction + independent need_curator + synthetic numbers",
            "-r", "zip"] if exists else
           ["kaggle", "datasets", "create", "-p", str(PKG), "-r", "zip"])
    print("running:", " ".join(cmd[:4]), "...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    out = (res.stdout or "") + (res.returncode and (res.stderr or "") or "")
    print(out.strip()[:2000])
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
