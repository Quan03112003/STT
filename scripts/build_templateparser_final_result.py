#!/usr/bin/env python3
"""Assemble the TemplateParser contract-v1 evidence bundle from the raw evaluation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREP = Path("/Users/hunggoodboy/Documents/qwen_v5_prep_v3_web_augmented")
OUT = ROOT / "Finetune/TemplateParser/benchmarks/golden_v1"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


raw = json.loads((OUT / "_raw_eval_contract_v1.json").read_text(encoding="utf-8"))
m = raw["metrics"]
manifest = json.loads(
    (ROOT / "Finetune/TemplateParser/model/MODEL_MANIFEST.json").read_text(encoding="utf-8"))
lock = json.loads((PREP / "QWEN_V5_DATA_LOCK.json").read_text(encoding="utf-8"))

adapter = ROOT / "Finetune/TemplateParser/model/adapter_model.safetensors"
hashes = {
    "TemplateParser_Golden_V5_FINAL.csv (ORIGINAL, unmodified)": sha(
        PREP / "TemplateParser_Golden_V5_FINAL.csv"),
    "V5_FIELD_REGISTRY.csv": sha(PREP / "V5_FIELD_REGISTRY.csv"),
    "QWEN_V5_DATA_LOCK.json": sha(PREP / "QWEN_V5_DATA_LOCK.json"),
    "templateparser_benchmark_v1.jsonl": sha(OUT / "templateparser_benchmark_v1.jsonl"),
    "label_contract.json": sha(OUT / "label_contract.json"),
    "predictions.jsonl": sha(OUT / "predictions.jsonl"),
    "errors.jsonl": sha(OUT / "errors.jsonl"),
    "scripts/build_templateparser_label_contract.py": sha(
        ROOT / "scripts/build_templateparser_label_contract.py"),
    "scripts/eval_templateparser_v5_contract_v1.py": sha(
        ROOT / "scripts/eval_templateparser_v5_contract_v1.py"),
    "adapter_model.safetensors (checkpoint-77, local)": sha(adapter),
    "adapter_config.json (checkpoint-77, local)": sha(
        ROOT / "Finetune/TemplateParser/model/adapter_config.json"),
}

result = {
    "component": "TemplateParser",
    "contract_version": "templateparser_v5_contract_v1",
    "model_version": "TemplateParser Qwen V5 / checkpoint-77",
    "model_artifact": {
        **{k: manifest[k] for k in (
            "base_model", "adapter_type", "sha256_adapter_model",
            "sha256_adapter_config", "production_status")},
        "selected_checkpoint": manifest["selected_checkpoint"],
        "selection_note": manifest["notes"],
        "local_path": "Finetune/TemplateParser/model/",
        "training_hyperparameters_recovered": {
            "source": "Finetune/TemplateParser/model/training_artifacts/"
                      "{trainer_state.json,training_args.bin}",
            "global_step": 77, "max_steps": 77, "num_train_epochs": 1,
            "per_device_train_batch_size": 1, "gradient_accumulation_steps": 8,
            "learning_rate": 2e-05, "seed": 42,
            "output_dir": "/kaggle/working/qwen_v5_checkpoints",
            "implied_training_examples": "77 optimizer steps x 8 = 609-616 examples",
            "implication": (
                "The V5 dataset in the prep workspace has 367 TRAIN rows (497 merged "
                "fingerprints in total). It cannot have produced 77 steps at "
                "batch 1 x accum 8. checkpoint-77 was therefore trained on a different, "
                "larger corpus that is not present in either workspace."),
        },
    },
    "deployment": {
        "platform": "Modal", "app": "p034-templateparser-v5", "class": "TemplateParserV5",
        "gpu": "T4", "health": raw["health"],
        "decoding": "greedy (do_sample=False), max_new_tokens=256",
        "backend_env": "TEMPLATE_PARSER_BACKEND=qwen_v5, "
                       "TEMPLATE_PARSER_FALLBACK_DEEPSEEK=false",
        "modified_by_this_evaluation": False,
    },
    "canonical_contract": {
        "file": "label_contract.json",
        "field_key": "36 Vietnamese snake_case keys from V5_FIELD_REGISTRY.csv "
                     "(35 KNOWN35 + 1 OPENWORLD)",
        "field_type": ["text", "date", "currency", "number"],
        "person_role": json.loads(
            (OUT / "label_contract.json").read_text(encoding="utf-8")
        )["canonical"]["person_role"],
        "alias_tables_proven": 4,
        "alias_tables_proven_detail": "person_role only, from production ROLE_ALIASES",
        "field_key_aliases_created": 0,
        "field_key_aliases_reason": (
            "The GOLDEN field_key vocabulary is already canonical: every non-empty "
            "gold_field_key in TRAIN, DEV and GOLDEN is a member of V5_FIELD_REGISTRY, "
            "with zero out-of-registry values. There was never a Golden-side taxonomy to "
            "repair. The divergence is entirely on the model side."),
    },
    "benchmark": {
        "name": "templateparser_benchmark_v1.jsonl (canonicalised GOLDEN split)",
        "derived_from": str(PREP / "TemplateParser_Golden_V5_FINAL.csv"),
        "original_preserved_unmodified": True,
        "rows": m["total_rows"],
        "gold_positive": m["n_gold_positive"], "gold_negative": m["n_gold_negative"],
        "status": "DEVELOPMENT_ONLY",
        "status_reason": (
            "The benchmark is internally sound — labels are canonical, no fingerprint / "
            "model_input / filename / template-family leakage against TRAIN or DEV, and "
            "MODEL_MANIFEST records that checkpoint-77 was selected on DEV, so GOLDEN was "
            "not consumed for model selection. It is nevertheless not a defensible FINAL "
            "benchmark: (a) n=34 with exactly ONE negative row, so specificity is "
            "unmeasurable; (b) 22/34 rows are SOURCE_DERIVED_RECONSTRUCTION rather than "
            "real documents; (c) coverage is 19 of 36 canonical keys at roughly one row "
            "per key, so per-class numbers carry no statistical weight; (d) the corpus "
            "that actually trained checkpoint-77 is unidentified, so leakage against the "
            "deployed model cannot be excluded on any axis. It is valid for what it was "
            "used for here: measuring contract conformance and schema reliability."),
        "previously_consumed_for_model_selection": False,
        "human_reviewed": "partially — V5_FIELD_OWNERSHIP_AUDIT.csv and "
                          "WEB_AUGMENT_PRODUCTION_VERIFICATION.csv record label review; no "
                          "second-annotator agreement figure exists",
    },
    "metrics": m,
    "schema_validity": {
        "schema_valid_rows": m["schema_valid_rows"],
        "schema_valid_rate": m["schema_valid_rate"],
        "violations": [
            {"count": 1, "type": "invalid_field_type",
             "emitted": "field_type='date_time'",
             "allowed": ["text", "date", "currency", "number"],
             "sample_id": "6552867552bbd8b64eea71c3aef461ba666e3a03",
             "file": "WEB01_LAICHAU_ND59_COMMUNITY.docx"},
        ],
        "separation_note": (
            "Schema validity is tracked independently of semantic correctness. "
            "date_time is NOT mapped to date: contract v1 lists it as unresolved so the "
            "production reliability defect stays visible."),
    },
    "production_batch_behaviour": raw["production_batch_behaviour"],
    "error_reason_histogram": raw["error_reason_histogram"],
    "leakage_check": {
        "axes_checked": ["fingerprint", "model_input", "original_filename",
                         "template_family", "normalized context_before",
                         "normalized previous_line"],
        "GOLDEN_vs_TRAIN": {"fingerprint": 0, "model_input": 0, "original_filename": 0,
                            "family": 0, "normalized_context_before": 12,
                            "normalized_previous_line": 8},
        "GOLDEN_vs_DEV": {"fingerprint": 0, "model_input": 0, "original_filename": 0,
                          "family": 0},
        "TRAIN_vs_DEV": {"fingerprint": 0, "model_input": 0, "original_filename": 0,
                         "family": 0},
        "verdict": "no instance-level leakage on any hard axis",
        "soft_overlap_note": (
            "The 12 context_before and 8 previous_line collisions are generic Vietnamese "
            "form boilerplate ('V/v:', 'Số:', 'Hôm nay, ngày', 'Chủ trì: Ông (bà)') shared "
            "by independent documents. They are lexical idioms, not repeated samples: not "
            "one full model_input or fingerprint is shared."),
        "caveat": (
            "This covers only the TRAIN/DEV splits sitting beside this GOLDEN file. "
            "Leakage against the corpus that actually trained checkpoint-77 could NOT be "
            "verified because that corpus is not identified anywhere in either workspace."),
        "split_disjointness": "GOLDEN, TRAIN and DEV share no template family",
    },
    "data_lock": {
        "file": "QWEN_V5_DATA_LOCK.json",
        "status": lock["status"],
        "ready_for_v5_training": lock["ready_for_v5_training"],
        "training_launched": lock["training_launched"],
        "failed_gates": lock["blocking_gates"],
        "passed_gates": lock["gates_passed"],
        "impact_classification": {
            "label_correctness": "NOT AFFECTED — '0 unresolved label conflicts' and "
                                 "'role output schema valid' are passed gates",
            "leakage": "NOT AFFECTED — '0 fingerprint/model_input/filename/family "
                       "leakage' is a passed gate, independently reconfirmed here",
            "provenance": "AFFECTED — 22/34 GOLDEN rows are reconstructions, 0 raw "
                          "externally downloaded DOCX",
            "distribution": "AFFECTED — negatives are 5/497 (1.01%) and all one "
                            "letterhead-underscore shape; DOT/ELLIPSIS negatives = 0 "
                            "although that is the shape production emits most "
                            "(4535/5455 local hits); GOLDEN covers 18/35 Known35 at "
                            "median 1 row/field",
            "sample_count": "AFFECTED — 34 GOLDEN rows, 1 negative",
            "training_readiness_only": False,
        },
        "reading": (
            "The gate failures are about negative supervision, class coverage and "
            "provenance, not about wrong labels or leakage. The 34 GOLDEN rows are not "
            "'unusable'; they are too small and too skewed to certify a final accuracy "
            "number, and their provenance is reconstruction-heavy. Note also "
            "training_launched=false: this dataset never trained a model, which is "
            "consistent with the recovered checkpoint-77 hyperparameters."),
    },
    "why_gold_and_model_diverged": {
        "conclusion": "D + C — GOLDEN belongs to the V5 task definition; the deployed "
                      "checkpoint does not implement it.",
        "detail": (
            "GOLDEN was never mis-mapped (option A is false: it is already canonical) and "
            "the training data was never remapped later (option B is false: TRAIN, DEV and "
            "GOLDEN are label-identical, all inside V5_FIELD_REGISTRY). The divergence is "
            "that checkpoint-77 was trained before/outside this dataset — its recovered "
            "step count implies ~610 training examples against the V5 set's 367 TRAIN rows, "
            "and QWEN_V5_DATA_LOCK.json records training_launched=false. The deployed "
            "prompt in src/modal/templateparser_v5.py also enumerates no vocabulary at all, "
            "so the checkpoint is free to emit an open English label space, which it does."),
    },
    "evaluation_config": {
        "mode": "inference only against the already-deployed Modal app",
        "client": "src.services.modal_templateparser_v5.predict_candidates (unmodified)",
        "input_fields": ["raw", "context_before", "previous_line", "context_after"],
        "passes": ["isolated: one candidate per RPC (scored)",
                   "production batch: all 34 in one RPC (reported, never scored)"],
        "contract_builder": "scripts/build_templateparser_label_contract.py",
        "eval_script": "scripts/eval_templateparser_v5_contract_v1.py",
        "retrained": False, "redeployed": False, "production_modified": False,
    },
    "sha256": hashes,
    "created_at": raw["created_at"],
}

(OUT / "templateparser_result.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

(OUT / "frozen_threshold.json").write_text(json.dumps({
    "component": "TemplateParser",
    "applicable": False,
    "value": None,
    "reason": ("Current TemplateParser V5 emits a structured boolean/classification result "
               "and exposes no tunable production confidence threshold."),
    "verified_by": [
        "src/config.py:218-222 — the only TEMPLATE_PARSER_* settings are backend, compare, "
        "enabled, timeout_seconds and fallback_deepseek; none is a score threshold",
        "src/modal/templateparser_v5.py — greedy decoding, no logprob or score is computed "
        "or returned",
        "src/services/modal_templateparser_v5.py — TemplatePrediction carries no confidence "
        "field",
    ],
}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

print(json.dumps(hashes, indent=2))
print("wrote templateparser_result.json + frozen_threshold.json")
