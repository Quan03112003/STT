#!/usr/bin/env python3
"""Assemble the compact PRIVATE Kaggle input package for Curator Government V1.

Text and adapter only - no audio, no secrets, no Repair V1, no optimizer state. The
fallback adapter is copied byte-for-byte and re-verified against its expected SHA on both
sides of the copy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "Finetune/curator_finetune/data/curator_government_v1_train"
PKG_NAME = "kaggle_curator_government_v1_input"
GOV = REPO / "Finetune/curator_finetune/data/government_v1"
IT85 = REPO / "Finetune/curator_finetune/kaggle_it85/dataset"
EVAL_IN = REPO / "Finetune/curator_finetune/kaggle_it85_eval/input"
FALLBACK = REPO / "Finetune/curator_finetune/runs/fallbacks/curator_stage1_it85_checkpoint22"
PKG = REPO / "Finetune/kaggle_curator_government_v1_input"

EXPECTED_FALLBACK_SHA = "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8"
REJECTED_REPAIR_SHA = "9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574"
SLUG = "khiemkk/curator-government-v1-input"

FORBIDDEN = (".env", ".flac", ".wav", ".mp3", ".m4a", ".pt", ".bin", ".ckpt")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    assert sha(src) == sha(dst), f"copy mismatch {src}"


def main() -> int:
    global DATA, PKG, SLUG
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-name", default="curator_government_v1_train")
    ap.add_argument("--pkg-name", default="kaggle_curator_government_v1_input")
    ap.add_argument("--slug", default="khiemkk/curator-government-v1-input")
    ap.add_argument("--title", default="Curator Government V1 Input")
    a = ap.parse_args()
    DATA = REPO / "Finetune/curator_finetune/data" / a.data_name
    PKG = REPO / "Finetune" / a.pkg_name
    SLUG = a.slug
    # ------------------------------------------------ fallback identity, before anything else
    src_adapter = FALLBACK / "adapter_model.safetensors"
    actual = sha(src_adapter)
    if actual != EXPECTED_FALLBACK_SHA:
        print(json.dumps({"STOP": "fallback adapter SHA mismatch", "path": str(src_adapter),
                          "actual": actual, "expected": EXPECTED_FALLBACK_SHA}, indent=2))
        return 2
    cfg = json.loads((FALLBACK / "adapter_config.json").read_text(encoding="utf-8"))
    assert cfg["peft_type"] == "LORA" and cfg["r"] == 16 and cfg["lora_alpha"] == 32
    assert set(cfg["target_modules"]) == {"q_proj", "k_proj", "v_proj", "o_proj"}
    assert actual != REJECTED_REPAIR_SHA

    if PKG.exists():
        shutil.rmtree(PKG)

    copy(src_adapter, PKG / "fallback_adapter/adapter_model.safetensors")
    copy(FALLBACK / "adapter_config.json", PKG / "fallback_adapter/adapter_config.json")
    (PKG / "fallback_adapter/README.md").write_text(
        "IT85 checkpoint-22 LoRA — the immutable Curator fallback.\n\n"
        f"adapter_model.safetensors SHA256: {actual}\n\n"
        "Loaded with `PeftModel.from_pretrained(base, path, is_trainable=True)` and trained\n"
        "further in place. Never merged into the base, never stacked under a second adapter.\n"
        f"Repair V1 ({REJECTED_REPAIR_SHA}) is rejected and is NOT in this package.\n",
        encoding="utf-8")

    for name in ("train_sft.jsonl", "dev_government.jsonl", "government_benchmark_sft.jsonl",
                 "train_canonical.jsonl", "dev_canonical.jsonl",
                 "government_benchmark_canonical.jsonl"):
        copy(DATA / name, PKG / "data" / name)
    for name in ("government_benchmark_v1.jsonl", "government_benchmark_v1_manifest.json"):
        copy(GOV / "benchmark_v1" / name, PKG / "data" / name)
    # immutable IT + public evaluation inputs, exactly as checkpoint-22 was scored on
    for name in ("dev.jsonl", "dev_sft.jsonl"):
        copy(IT85 / name, PKG / "data/legacy_eval" / name)
    for name in ("final_eval_ids.json", "it_eval_ids.json", "base_outputs.jsonl",
                 "base_metrics.json"):
        copy(EVAL_IN / name, PKG / "data/legacy_eval" / name)
    for name in ("final_outputs.jsonl", "final_metrics.json", "it_metrics.json"):
        copy(FALLBACK / name, PKG / "data/legacy_eval/fallback_checkpoint22" / name)

    for name in ("training_mix_manifest.json", "dataset_audit.json", "dataset_hashes.json",
                 "source_provenance.json", "benchmark_views.json"):
        copy(DATA / name, PKG / "manifests" / name)

    (PKG / "dataset-metadata.json").write_text(json.dumps({
        "title": a.title,
        "id": SLUG,
        "licenses": [{"name": "CC-BY-4.0"}],
        "isPrivate": True,
    }, indent=2) + "\n", encoding="utf-8")

    # ------------------------------------------------ package safety sweep
    bad = [str(p.relative_to(PKG)) for p in PKG.rglob("*")
           if p.is_file() and p.name.lower().endswith(FORBIDDEN)
           and p.name != "adapter_model.safetensors"]
    secrets = []
    for p in PKG.rglob("*"):
        if p.is_file() and p.suffix in (".json", ".jsonl", ".md"):
            text = p.read_text(encoding="utf-8", errors="ignore")
            if any(m in text for m in ("KAGGLE_KEY", "sk-or-v1-", "sk-proj-", "AIzaSy", "hf_")):
                secrets.append(str(p.relative_to(PKG)))
    repair = [str(p.relative_to(PKG)) for p in PKG.rglob("*.safetensors")
              if sha(p) == REJECTED_REPAIR_SHA]

    # dataset-metadata.json is a Kaggle control file consumed by the CLI at push time - it is
    # never itself served back as dataset content, so it must never appear in the verification
    # manifest the notebook checks against, or hash verification fails on a phantom file.
    files = sorted(p for p in PKG.rglob("*")
                   if p.is_file() and p.name != "dataset-metadata.json")
    hashes = {str(p.relative_to(PKG)): sha(p) for p in files}
    total = sum(p.stat().st_size for p in files)
    manifest = {
        "package": a.pkg_name,
        "kaggle_slug": SLUG,
        "is_private": True,
        "files": len(files),
        "total_bytes": total,
        "total_mb": round(total / 2**20, 2),
        "fallback_adapter_sha256": actual,
        "fallback_sha_matches_expected": True,
        "repair_v1_present": bool(repair),
        "forbidden_media_or_env_files": bad,
        "possible_secret_matches": secrets,
        "sha256": hashes,
    }
    (PKG / "manifests/package_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    ok = not bad and not secrets and not repair
    print(json.dumps({**manifest, "sha256": f"<{len(hashes)} entries>",
                      "PACKAGE_READY": ok}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
