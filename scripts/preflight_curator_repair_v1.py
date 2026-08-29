#!/usr/bin/env python3
"""Local, offline hard gate for the Curator Repair V1 Kaggle package."""
from __future__ import annotations

import ast
import hashlib
import json
import py_compile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CURATOR = ROOT / "Finetune"
DATA = CURATOR / "_shared/corpus/curator_repair_v1"
PACKAGE = CURATOR / "_shared/kaggle_packages/curator_repair_v1/upload_minimal"
KERNEL_DIR = CURATOR / "_archive/curator/kaggle_kernels/repair_v1"
KERNEL = KERNEL_DIR / "curator_stage1_it85_repair_v1.py"
FALLBACK = CURATOR / "_archive/curator/model/curator_stage1_it85_checkpoint22"
EXPECTED_FALLBACK_SHA = "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    required_private = {"repair_train_sft.jsonl", "adapter_model.safetensors", "adapter_config.json", "dataset-metadata.json"}
    missing = sorted(name for name in required_private if not (PACKAGE / name).is_file())
    require(not missing, f"missing private package files: {missing}")
    actual = {path.name for path in PACKAGE.iterdir() if path.is_file()}
    require(actual == required_private, f"non-minimal upload package: {sorted(actual - required_private)}")
    require(KERNEL.is_file() and (KERNEL_DIR / "kernel-metadata.json").is_file(), "missing kernel files")
    for path in (ROOT / "scripts/build_curator_repair_v1.py", ROOT / "scripts/preflight_curator_repair_v1.py", KERNEL):
        py_compile.compile(str(path), doraise=True)
    for path in PACKAGE.iterdir():
        if path.suffix == ".json": read_json(path)
        elif path.suffix == ".jsonl": read_jsonl(path)
    hashes = read_json(DATA / "repair_hashes.json")
    require(not {name: (expected, sha(DATA / name)) for name, expected in hashes.items() if sha(DATA / name) != expected}, "repair source hash mismatch")
    require(sha(DATA / "repair_train_sft.jsonl") == sha(PACKAGE / "repair_train_sft.jsonl"), "packaged SFT differs from audited repair source")
    require(sha(FALLBACK / "adapter_model.safetensors") == EXPECTED_FALLBACK_SHA, "immutable fallback hash mismatch")
    require(sha(PACKAGE / "adapter_model.safetensors") == EXPECTED_FALLBACK_SHA, "packaged fallback hash mismatch")
    fallback_manifest = read_json(FALLBACK / "FALLBACK_MANIFEST.json")
    require(fallback_manifest["status"] == "IMMUTABLE_FALLBACK", "fallback is not marked immutable")
    require(fallback_manifest["adapter_sha256"] == EXPECTED_FALLBACK_SHA, "fallback manifest SHA mismatch")
    repair = read_jsonl(DATA / "repair_train.jsonl")
    sft = read_jsonl(PACKAGE / "repair_train_sft.jsonl")
    require(len(repair) == len(sft) == 160, "repair exposure count is not 160")
    originals = [row["repair_metadata"]["original_sample_id"] for row in repair]
    require(len(set(originals)) == 160, "repair exposures are not unique")
    require(all(row["repair_metadata"]["repeat_index"] == 0 for row in repair), "unexpected replay")
    require([row["sample_id"] for row in repair] == [row["sample_id"] for row in sft], "canonical/SFT order mismatch")
    lengths = read_json(DATA / "repair_length_report.json")
    require(lengths["max_serialized_tokens"] <= 2048 and lengths["count_over_2048"] == 0, "length hard gate failed")
    require(lengths["prompt_truncation"] == lengths["target_truncation"] == lengths["mask_failures"] == 0, "truncation or masking hard gate failed")
    mining = read_json(DATA / "repair_mining_report.json")
    percentages = mining["selected_supervised_token_percentages"]
    ranges = {
        "A_HARD_WORKSHOP_TECHNICAL": (55, 65), "B_STRUCTURAL_MULTI_SEGMENT": (15, 25),
        "C_WORKSHOP_IDENTITY_LIGHT": (8, 12), "D_PUBLIC_REGULARIZER": (8, 12),
    }
    require(all(low <= percentages[bucket] <= high for bucket, (low, high) in ranges.items()), "supervised-token mix hard gate failed")
    dataset_meta = read_json(PACKAGE / "dataset-metadata.json")
    kernel_meta = read_json(KERNEL_DIR / "kernel-metadata.json")
    require(dataset_meta["id"] == "khiemkk/curator-stage1-it85-repair-v1" and dataset_meta["isPrivate"] is True, "private dataset metadata invalid")
    require(kernel_meta["id"] == "khiemkk/curator-stage1-it85-repair-v1-t4", "kernel id invalid")
    require(kernel_meta["is_private"] is True and kernel_meta["enable_gpu"] is True and kernel_meta["enable_internet"] is False, "kernel privacy/GPU metadata invalid")
    require(kernel_meta["machine_shape"] == "NvidiaTeslaT4", "kernel is not configured for T4")
    require(set(kernel_meta["dataset_sources"]) == {"khiemkk/curator-stage1-it85-repair-v1", "khiemkk/curator-smoke-deps", "khiemkk/curator-stage1-it85-v2", "khiemkk/curator-stage1-it85-checkpoint22"}, "kernel dataset sources invalid")
    require(kernel_meta["kernel_sources"] == ["khiemkk/curator-stage1-it85-eval-t4"], "historical fallback evaluation source missing")
    source = KERNEL.read_text(encoding="utf-8")
    ast.parse(source)
    forbidden = ["get_peft_model(", ".evaluate(", "resume_from_checkpoint", "learning_rate=1e-4", "QueryRewriter"]
    require(not [token for token in forbidden if token in source], "kernel contains a forbidden training operation")
    required_snippets = [
        "PeftModel.from_pretrained(base, adapter_path, is_trainable=trainable)",
        "learning_rate=3e-5", "warmup_steps=1", "lr_scheduler_type='constant_with_warmup'",
        "EXPECTED_EXPOSURES = 160", "EXPECTED_STEPS = 10", "num_train_epochs'] = 1",
        "trainer.state.global_step == EXPECTED_STEPS", "trainer_eval_loss_run': False",
        "shutil.rmtree(preflight_root)", "assert sha(FALLBACK / 'adapter_model.safetensors') == EXPECTED_FALLBACK_SHA",
    ]
    require(not [snippet for snippet in required_snippets if snippet not in source], "kernel is missing a required continual-training invariant")
    require(sha(ROOT / "data/glossary.txt") in source and sha(ROOT / "data/tech_terms.txt") in source, "kernel term-source hashes do not match repository files")
    print(json.dumps({
        "LOCAL_PRECHECK_PASS": True,
        "fallback_sha256": EXPECTED_FALLBACK_SHA,
        "repair_train_sft_sha256": sha(PACKAGE / "repair_train_sft.jsonl"),
        "unique_original_examples": 160,
        "total_exposures": 160,
        "supervised_token_percentages": percentages,
        "max_serialized_tokens": lengths["max_serialized_tokens"],
        "private_dataset_id": dataset_meta["id"],
        "private_kernel_id": kernel_meta["id"],
        "uploaded_files": sorted(required_private),
        "forbidden_operation_hits": 0,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
