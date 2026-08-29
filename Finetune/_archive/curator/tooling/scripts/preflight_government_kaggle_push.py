#!/usr/bin/env python3
"""Spec S30 pre-push gate. Refuses the push if any hard condition fails.

Checks the things that would waste a T4 run or, worse, silently produce an invalid
experiment: wrong starting adapter, Repair V1 anywhere near the package, leakage,
truncation, a second PEFT adapter, a public dataset/kernel, or a secret in an artifact.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PKG = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "Finetune/kaggle_curator_government_v1_upload"
DATA = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "Finetune/curator_finetune/data/curator_government_v1_train"
BENCH = ROOT / "Finetune/curator_finetune/data/government_v1/benchmark_v1/government_benchmark_v1.jsonl"
FALLBACK_SHA = "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8"
REPAIR_SHA = "9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574"
BENCH_SHA = "2972642b31a7128e385d821ee85a23210c69b81736b33bafb0b5ccbbbc4d2e49"
SECRET = re.compile(r"sk-or-v1-|sk-proj-|AIzaSy|hf_[A-Za-z0-9]{20}|KAGGLE_KEY|BEGIN [A-Z ]*PRIVATE KEY")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    kernel_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else \
        ROOT / "Finetune/curator_finetune/kaggle_government_v1/kernel"
    km = json.loads((kernel_dir / "kernel-metadata.json").read_text(encoding="utf-8"))
    dm = json.loads((PKG / "dataset-metadata.json").read_text(encoding="utf-8"))
    mix = json.loads((DATA / "training_mix_manifest.json").read_text(encoding="utf-8"))
    nb = json.loads((kernel_dir / km["code_file"]).read_text(encoding="utf-8"))
    nb_src = "\n".join("".join(c["source"]) for c in nb["cells"])
    # AST, not substring: a prose comment saying get_peft_model() is never called must not
    # trip the gate, while peft.get_peft_model(...) must.
    peft_calls = sum(
        1 for cell in nb["cells"] for n in ast.walk(ast.parse("".join(cell["source"])))
        if isinstance(n, ast.Call) and (getattr(n.func, "id", None) == "get_peft_model"
                                        or getattr(n.func, "attr", None) == "get_peft_model"))
    adapters = [p for p in PKG.rglob("*.safetensors")]
    secrets = [str(p.relative_to(PKG)) for p in PKG.rglob("*")
               if p.is_file() and p.suffix in (".json", ".jsonl", ".md", ".py", ".ipynb")
               and SECRET.search(p.read_text(encoding="utf-8", errors="ignore"))]

    g = {
        "dataset_private": dm.get("isPrivate") is True,
        "kernel_private": km.get("is_private") is True,
        "gpu_enabled": km.get("enable_gpu") is True,
        "t4_machine": km.get("machine_shape") == "NvidiaTeslaT4",
        "qwen_model_source": any("qwen2.5" in s and "7b-instruct" in s
                                 for s in km.get("model_sources", [])),
        "input_dataset_attached": dm["id"] in km.get("dataset_sources", []),
        "deps_dataset_attached": any("deps" in s for s in km.get("dataset_sources", [])),
        "exactly_one_adapter_in_package": len(adapters) == 1,
        "fallback_sha_correct": bool(adapters) and sha(adapters[0]) == FALLBACK_SHA,
        "repair_v1_absent": all(sha(p) != REPAIR_SHA for p in adapters),
        "repair_v1_sha_not_loadable_in_nb": "REJECTED_REPAIR_SHA" in nb_src
                                            and "is_trainable=True" in nb_src,
        "no_get_peft_model_call": peft_calls == 0,
        "single_adapter_assertion_present": "exactly one adapter, found" in nb_src,
        "zero_leakage": not any(mix["leakage_checks"].values()),
        "zero_hard_gate_failures": not any(mix["hard_gates"].values()),
        "zero_target_truncation": mix["length_audit"]["target_truncation"] == 0,
        "zero_over_2048": mix["length_audit"]["count_over_2048"] == 0,
        "benchmark_unmodified": sha(BENCH) == BENCH_SHA,
        "no_secrets_in_package": not secrets,
        "manifest_has_no_control_file": "dataset-metadata.json" not in json.loads(
            (PKG / "package_manifest.json").read_text(encoding="utf-8"))["sha256"],
    }
    failed = [k for k, v in g.items() if not v]
    report = {"kernel": km["id"], "dataset": dm["id"], "gates": g, "failed": failed,
              "secrets_found": secrets, "PREFLIGHT_PASS": not failed}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
