#!/usr/bin/env python3
"""Assemble the PRIVATE Kaggle input package for the Curator router benchmark.

Generation only - this package carries NO training data and NO optimizer state, because the
router benchmark must not be able to train anything even by accident.

SPLIT ISOLATION IS PHYSICAL, NOT POLICY. The `dev` package contains ONLY the Government DEV
blocks; the frozen benchmark is simply absent from it. A calibration run therefore cannot
touch the final benchmark even if the notebook were wrong, which is a stronger guarantee
than remembering not to look.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

FALLBACK = REPO / "Finetune/_archive/curator/model/curator_stage1_it85_checkpoint22"
GOV = REPO / "Finetune/_shared/corpus/curator_government_v2_train"
EXPECTED_FALLBACK_SHA = "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8"
FORBIDDEN_SHA = {
    "9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574": "Repair V1",
    "16e1cd989f8383d93e0503b5ada11904d176bd14b87d8dcceb4a0ab89545747b": "Government V1",
    "76d473d459b478887e4bb40be164d70d483aa30ae5d13fe0ae4e932344fde7ef": "Government V2",
    "fe0d08806bec9737699cf8e1cf8b62823e1555b887fd33c6cfbf2a07ec5104da": "LR probe 3e-5",
    "7e3c293e96582728d3f7656be5fef91451894816294a69fc182f3e470459bd2d": "LR probe 1e-4",
    "27efca4d6a41246f3977f9c3efe8455c01ed7453001e1bb79063aa48c88b7f79": "old Qwen adapter",
}
FORBIDDEN_EXT = (".env", ".flac", ".wav", ".mp3", ".m4a", ".pt", ".ckpt")

SPLITS = {
    "dev": {"sft": "dev_government.jsonl", "canonical": "dev_canonical.jsonl",
            "slug": "khiemkk/curator-router-dev-input", "title": "Curator Router DEV Input"},
    "final": {"sft": "government_benchmark_sft.jsonl",
              "canonical": "government_benchmark_canonical.jsonl",
              "slug": "khiemkk/curator-router-final-input",
              "title": "Curator Router Final Input"},
}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    assert sha(src) == sha(dst), f"copy mismatch {src}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=sorted(SPLITS), required=True)
    a = ap.parse_args()
    spec = SPLITS[a.split]
    pkg = REPO / f"Finetune/_shared/kaggle_packages/curator_router_{a.split}_input"

    src_adapter = FALLBACK / "adapter_model.safetensors"
    actual = sha(src_adapter)
    if actual in FORBIDDEN_SHA:
        print(json.dumps({"STOP": "forbidden adapter", "which": FORBIDDEN_SHA[actual]}, indent=2))
        return 2
    if actual != EXPECTED_FALLBACK_SHA:
        print(json.dumps({"STOP": "fallback adapter SHA mismatch", "actual": actual,
                          "expected": EXPECTED_FALLBACK_SHA}, indent=2))
        return 2
    cfg = json.loads((FALLBACK / "adapter_config.json").read_text(encoding="utf-8"))
    assert cfg["peft_type"] == "LORA" and cfg["r"] == 16 and cfg["lora_alpha"] == 32
    assert set(cfg["target_modules"]) == {"q_proj", "k_proj", "v_proj", "o_proj"}

    if pkg.exists():
        shutil.rmtree(pkg)
    copy(src_adapter, pkg / "fallback_adapter/adapter_model.safetensors")
    copy(FALLBACK / "adapter_config.json", pkg / "fallback_adapter/adapter_config.json")

    # Confidence is attached HERE, on the host, by re-deriving it from the stored PhoWhisper
    # word probabilities. Doing it offline in the notebook would need the raw word file, which
    # has no business travelling to a GPU that only has to generate text.
    from router_confidence_recon import load_split

    canonical = load_split(spec["canonical"])
    conf_rows = [{
        "sample_id": x["sample_id"], "source_id": x["source_id"], "block_id": x["block_id"],
        "segments": [{"id": s["id"], "start_ms": s["start_ms"], "end_ms": s["end_ms"],
                      "text_raw": s["text"], "confidence": s["confidence"],
                      "n_words": s["n_words"]} for s in x["input_segments"]],
        "gold": [{"id": g["id"], "text": g["text"]} for g in x["target_segments"]],
    } for x in canonical]
    (pkg / "data").mkdir(parents=True, exist_ok=True)
    (pkg / "data/canonical_with_confidence.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in conf_rows),
        encoding="utf-8")
    copy(GOV / spec["sft"], pkg / "data/prompts_sft.jsonl")

    workshop_blocks = 0
    if a.split == "final":
        # The 82 Workshop segments carrying the REAL production confidence ride along so the
        # single GPU pass also covers the transfer check. They are DIAGNOSTIC ONLY: T is
        # already frozen from Government DEV before this package is ever built.
        from build_workshop_confidence_diagnostic import build as build_workshop

        wcanon, wprompts = build_workshop()
        workshop_blocks = len(wcanon)
        (pkg / "data/workshop_canonical_with_confidence.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in wcanon),
            encoding="utf-8")
        (pkg / "data/workshop_prompts_sft.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in wprompts),
            encoding="utf-8")

    (pkg / "dataset-metadata.json").write_text(json.dumps({
        "title": spec["title"], "id": spec["slug"],
        "licenses": [{"name": "CC-BY-4.0"}], "isPrivate": True}, indent=2) + "\n",
        encoding="utf-8")

    bad = [str(p.relative_to(pkg)) for p in pkg.rglob("*") if p.is_file()
           and p.name.lower().endswith(FORBIDDEN_EXT)]
    secrets = [str(p.relative_to(pkg)) for p in pkg.rglob("*") if p.is_file()
               and p.suffix in (".json", ".jsonl")
               and any(m in p.read_text(encoding="utf-8", errors="ignore")
                       for m in ("KAGGLE_KEY", "sk-or-v1-", "sk-proj-", "AIzaSy", "hf_"))]
    files = sorted(p for p in pkg.rglob("*") if p.is_file() and p.name != "dataset-metadata.json")
    manifest = {
        "package": pkg.name, "split": a.split, "kaggle_slug": spec["slug"], "is_private": True,
        "files": len(files), "total_mb": round(sum(p.stat().st_size for p in files) / 2**20, 2),
        "fallback_adapter_sha256": actual,
        "blocks": len(conf_rows),
        "segments": sum(len(r["segments"]) for r in conf_rows),
        "sources": sorted({r["source_id"] for r in conf_rows}),
        "contains_training_data": False,
        "contains_other_split": False,
        "workshop_diagnostic_blocks": workshop_blocks,
        "forbidden_media_or_env_files": bad, "possible_secret_matches": secrets,
        "sha256": {str(p.relative_to(pkg)): sha(p) for p in files},
    }
    (pkg / "package_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    ok = not bad and not secrets
    print(json.dumps({**manifest, "sha256": f"<{len(files)} entries>", "PACKAGE_READY": ok},
                     ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
