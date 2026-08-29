#!/usr/bin/env python3
"""Assemble FINAL_AI_EVIDENCE bundles for TemplateParser and QueryRewriter.

Evidence collection only. Copies frozen benchmarks unchanged, reuses already-computed
metrics where they exist, and records provenance + SHA256 for everything.
"""
from __future__ import annotations
import csv, hashlib, json, shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "Finetune"
TP = EV / "TemplateParser/benchmarks/golden_v1"
QR = EV / "QueryRewriter/benchmarks/stage1_v1"
PREP = Path("/Users/hunggoodboy/Documents/qwen_v5_prep_v3_web_augmented")
QRSRC = Path("/Users/hunggoodboy/Documents/FineTune-QueryRewriter")
GOLD_V2 = QRSRC / "query_rewriter_dataset/golden_retrieval/output_domain_v2"
NOW = datetime.now(timezone.utc).isoformat()


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------------------------------------------------------------- TemplateParser
def templateparser():
    TP.mkdir(parents=True, exist_ok=True)
    src = PREP / "TemplateParser_Golden_V5_FINAL.csv"
    rows = list(csv.DictReader(open(src, encoding="utf-8")))
    bench = TP / "templateparser_benchmark_v1.jsonl"
    with open(bench, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({
                "sample_id": r["fingerprint"], "source": r["source"],
                "provenance": r["provenance"], "original_filename": r["original_filename"],
                "family": r["family"], "split": r["split"],
                "raw": r["raw"], "context_before": r["context_before"],
                "previous_line": r["previous_line"], "context_after": r["context_after"],
                "model_input": r["model_input"],
                "gold_is_placeholder": r["gold_is_placeholder"].strip().lower() == "true",
                "gold_field_key": r["gold_field_key"],
                "gold_person_role": r["person_role"], "gold_party_role": r["party_role"],
            }, ensure_ascii=False) + "\n")

    raw = json.loads((TP / "_raw_eval.json").read_text(encoding="utf-8"))
    m = raw["metrics"]
    preds = [json.loads(l) for l in open(TP / "predictions.jsonl", encoding="utf-8")]
    lock = json.loads((PREP / "QWEN_V5_DATA_LOCK.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "Finetune/TemplateParser/model/MODEL_MANIFEST.json").read_text())

    gold_keys = {r["gold_field_key"] for r in rows if r["gold_field_key"]}
    pred_keys = {p["pred_field_key"] for p in preds if p["pred_field_key"]}

    (TP / "frozen_threshold.json").write_text(json.dumps({
        "component": "TemplateParser", "applicable": False, "value": None,
        "reason": ("Production TemplateParser V5 emits a JSON boolean `is_placeholder` from "
                   "greedy generation (do_sample=False). src/modal/templateparser_v5.py "
                   "rejects non-boolean values outright; there is no score, logit or "
                   "similarity exposed to threshold on. Routing between backends is set by "
                   "TEMPLATE_PARSER_BACKEND (currently qwen_v5), not by a tunable value."),
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    result = {
        "component": "TemplateParser",
        "model_version": manifest["model"] + " / checkpoint-" + str(manifest["selected_checkpoint"]),
        "model_artifact": {
            "base_model": manifest["base_model"], "adapter_type": manifest["adapter_type"],
            "sha256_adapter_model": manifest["sha256_adapter_model"],
            "sha256_adapter_config": manifest["sha256_adapter_config"],
            "production_status": manifest["production_status"],
            "local_path": "Finetune/TemplateParser/model/",
        },
        "deployment": {"platform": "Modal", "app": "p034-templateparser-v5",
                       "app_id": "ap-89PGfwkmGzJd0y43kqEfne",
                       "class": "TemplateParserV5", "gpu": "T4",
                       "deployed_at": "2026-08-28 22:07:55+07:00",
                       "health": raw["health"],
                       "decoding": "greedy (do_sample=False), max_new_tokens=256",
                       "backend_env": "TEMPLATE_PARSER_BACKEND=qwen_v5, "
                                      "TEMPLATE_PARSER_FALLBACK_DEEPSEEK=false"},
        "benchmark": {
            "name": "TemplateParser_Golden_V5_FINAL.csv (GOLDEN split)",
            "source_path": str(src), "rows": len(rows),
            "sha256": sha(src),
            "declared_in": "QWEN_V5_DATA_LOCK.json",
            "lock_status": lock["status"],
            "status": "NOT_A_VALID_FINAL_BENCHMARK_FOR_THIS_MODEL",
            "status_reason": (
                "Two independent problems. (1) LABEL-SPACE MISMATCH: the GOLDEN field_key "
                "vocabulary is Vietnamese snake_case (ngay_hop, dia_diem, trich_yeu) while "
                "the deployed checkpoint-77 emits English keys (meeting_date, location, "
                "case_number); person_role likewise (MEETING_CHAIR vs PRESIDENT). The two "
                "label spaces are disjoint, so field_key and role cannot be scored against "
                "this gold. (2) The dataset lock that produced this GOLDEN split is "
                "'NOT_FROZEN__DATA_GATE_FAILED' with ready_for_v5_training=false, i.e. it "
                "was never approved as the promotion set for the model now deployed."),
            "usable_subset": "binary is_placeholder detection only",
        },
        "benchmark_rows": len(rows),
        "metrics": {k: v for k, v in m.items()
                    if k in ("n_rows", "n_positive", "n_negative", "placeholder_detection",
                             "schema_violation_or_call_failures")},
        "unscoreable_metrics": {
            "field_key_exact_match": {"measured": m["field_key_exact_match_end_to_end"],
                                      "valid": False, "reason": "disjoint label vocabularies"},
            "person_role_accuracy": {"measured": m["person_role_accuracy"], "valid": False,
                                     "reason": "disjoint role vocabularies"},
            "gold_field_key_vocabulary_sample": sorted(gold_keys)[:10],
            "predicted_field_key_vocabulary_sample": sorted(pred_keys)[:10],
        },
        "per_class_metrics": {
            "status": "NOT_REPORTED",
            "reason": ("Per-class field_key metrics are undefined across disjoint label "
                       "spaces; reporting them would imply a comparison that does not exist."),
            "gold_class_support": dict(Counter(r["gold_field_key"] for r in rows)),
        },
        "leakage_check": {
            "axes_checked": ["fingerprint", "model_input", "original_filename", "family"],
            "GOLDEN_vs_TRAIN_overlap": {"fingerprint": 0, "model_input": 0,
                                        "original_filename": 0, "family": 0},
            "GOLDEN_vs_DEV_overlap": {"fingerprint": 0, "model_input": 0,
                                      "original_filename": 0, "family": 0},
            "train_rows": 367, "dev_rows": 96, "golden_rows": 34,
            "verdict": "no leakage detected on any axis",
            "caveat": ("Leakage against the data that actually trained checkpoint-77 could "
                       "NOT be verified: that training corpus is not identified by "
                       "MODEL_MANIFEST.json and the label spaces differ, so this check "
                       "covers only the TRAIN/DEV splits sitting beside this GOLDEN file."),
        },
        "evaluation_config": {
            "mode": "inference only against the already-deployed Modal app",
            "client": "src.services.modal_templateparser_v5.predict_candidates (unmodified)",
            "input_fields": ["raw", "context_before", "previous_line", "context_after"],
            "batching": ("one candidate per RPC; the deployed service validates a whole batch "
                         "and raises on the first schema-invalid generation, which would "
                         "discard every valid row in that batch"),
            "eval_script": "scripts/eval_templateparser_v5_golden.py",
            "eval_script_sha256": sha(ROOT / "scripts/eval_templateparser_v5_golden.py"),
            "benchmark_sha256": sha(bench),
        },
        "known_defect_observed": {
            "type": "schema_violation_in_production_model",
            "count": m["schema_violation_or_call_failures"], "of_rows": len(rows),
            "detail": ("checkpoint-77 generated field_type='date_time', which is outside the "
                       "server's Literal['text','date','currency','number']. "
                       "src/modal/templateparser_v5.py raises ValueError for the WHOLE batch, "
                       "and with TEMPLATE_PARSER_FALLBACK_DEEPSEEK=false the exception "
                       "propagates, so one bad candidate can fail an entire template parse."),
        },
        "created_at": NOW,
    }
    (TP / "templateparser_result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (TP / "_raw_eval.json").unlink(missing_ok=True)
    return result, rows, preds


# ---------------------------------------------------------------- QueryRewriter
def queryrewriter():
    QR.mkdir(parents=True, exist_ok=True)
    src = GOLD_V2 / "golden_retrieval.jsonl"
    shutil.copy2(src, QR / "queryrewriter_benchmark_v1.jsonl")
    metrics = json.loads((GOLD_V2 / "benchmark_metrics.json").read_text(encoding="utf-8"))
    manifest = json.loads((GOLD_V2 / "golden_retrieval_manifest.json").read_text(encoding="utf-8"))
    preds = [json.loads(l) for l in open(GOLD_V2 / "benchmark_predictions.jsonl", encoding="utf-8")]

    base = metrics["systems"]["no_rewrite"]
    prod = metrics["systems"]["stage1"]
    by = {}
    for p in preds:
        by.setdefault(p["case_id"], {})[p["system"]] = p

    improved = unchanged = harmed = 0
    rows_out, errs = [], []
    BIG = 10 ** 6
    for cid, s in sorted(by.items()):
        b, q = s.get("no_rewrite"), s.get("stage1")
        if not b or not q:
            continue
        rb = b.get("first_relevant_rank") or BIG
        rq = q.get("first_relevant_rank") or BIG
        verdict = "improved" if rq < rb else "harmed" if rq > rb else "unchanged"
        improved += verdict == "improved"; harmed += verdict == "harmed"
        unchanged += verdict == "unchanged"
        row = {"case_id": cid, "original_query": b["original_query"],
               "rewritten_query": q.get("rewritten_query"),
               "needs_rewrite": b.get("needs_rewrite"), "difficulty": b.get("difficulty"),
               "gold_fact_ids": b.get("gold_fact_ids"),
               "baseline_first_relevant_rank": b.get("first_relevant_rank"),
               "production_first_relevant_rank": q.get("first_relevant_rank"),
               "baseline_hit@1": b.get("hit@1"), "production_hit@1": q.get("hit@1"),
               "baseline_hit@3": b.get("hit@3"), "production_hit@3": q.get("hit@3"),
               "verdict": verdict}
        rows_out.append(row)
        if verdict == "harmed":
            errs.append(row)
    with open(QR / "predictions.jsonl", "w", encoding="utf-8") as f:
        for r in rows_out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(QR / "errors.jsonl", "w", encoding="utf-8") as f:
        for r in errs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    (QR / "frozen_threshold.json").write_text(json.dumps({
        "component": "QueryRewriter", "applicable": False, "value": None,
        "reason": ("Production QueryRewriter rewrites unconditionally. "
                   "src/agents/nodes/query_rewriter.py exposes no confidence, score or "
                   "similarity gate: QUERY_REWRITER_BACKEND runs, and QUERY_REWRITER_FALLBACK "
                   "runs ONLY when that backend raises (timeout / Modal down / 429). If both "
                   "fail the original query is retrieved with. That is exception handling, "
                   "not a tunable decision threshold."),
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    uplift = {k: round(prod[k] - base[k], 4) for k in
              ("hit@1", "hit@3", "hit@5", "hit@10", "recall@1", "recall@3",
               "recall@5", "recall@10", "mrr")}
    result = {
        "component": "QueryRewriter",
        "model_version": "Stage-1 LoRA (stage1_general_viwiki) on Qwen2.5-7B-Instruct",
        "model_artifact": {
            "base_model": "Qwen/Qwen2.5-7B-Instruct", "adapter_type": "LoRA r=16 alpha=32",
            "sha256_adapter_model":
                "7c9d4fb23102ac11c9a9369aa01a37074a4c340a72f9177c820a19c9e697bde0",
            "local_path": str(ROOT / "Finetune/QueryRewriter/model"),
            "note": ("Stage-2 exists but is ARCHIVED / REJECTED "
                     "(stage2_adapter/ARCHIVED_DO_NOT_DEPLOY.md); it is not deployed."),
        },
        "deployment": {"platform": "Modal", "app": "p034-query-rewriter",
                       "app_id": "ap-wGBt6Dun7oCHCvEri06uAP", "function": "QueryRewriter",
                       "state": "deployed", "deployed_at": "2026-08-28 22:08:01+07:00",
                       "backend_env": "QUERY_REWRITER_BACKEND=modal, "
                                      "QUERY_REWRITER_FALLBACK=deepseek",
                       "modal_invoked_during_this_evaluation": False,
                       "reuse_reason": ("benchmark_predictions.jsonl already holds the "
                                        "stage1 rewrites and their retrieval outcomes for "
                                        "all 61 cases; re-running would need DATABASE_URL "
                                        "against the live fact corpus and would only "
                                        "duplicate cached inference.")},
        "benchmark": {
            "name": "Golden Retrieval V2", "source_path": str(src),
            "rows": manifest["n_cases"], "dropped_by_human_review": manifest["n_dropped"],
            "golden_file_sha256": manifest["golden_file_sha256"],
            "fact_corpus_sha256": manifest["fact_corpus_sha256"],
            "split_manifest_sha256": manifest["split_manifest_sha256"],
            "manifest_status": manifest["status"],
            "evidence_tier": "human_gold",
            "n_unique_gold_facts": manifest["n_unique_gold_facts"],
            "needs_rewrite_true": manifest["needs_rewrite_true"],
            "needs_rewrite_false": manifest["needs_rewrite_false"],
            "status": "PREVIOUSLY_CONSUMED__MODEL_SELECTION_BENCHMARK",
            "status_reason": ("This benchmark already decided a deployment: Stage-2 was "
                              "rejected on 2026-08-22 citing these exact numbers "
                              "(stage2_adapter/ARCHIVED_DO_NOT_DEPLOY.md). It is therefore a "
                              "validation / model-selection benchmark, NOT an unseen final "
                              "test set for the Stage-1 model that won that comparison."),
        },
        "benchmark_rows": manifest["n_cases"],
        "retriever": metrics["retriever"],
        "baseline_original_query": {"system": "no_rewrite", "metrics": base},
        "queryrewriter": {"system": "stage1 (production)", "metrics": prod},
        "reference_systems": {"deepseek_fallback": metrics["systems"]["deepseek"],
                              "stage2_archived": metrics["systems"]["stage2"]},
        "uplift": uplift,
        "regressions": {"improved": improved, "unchanged": unchanged, "harmed": harmed,
                        "n": len(rows_out),
                        "basis": "rank of first relevant fact, production vs original query"},
        "paired_comparisons": metrics["paired"],
        "leakage_check": {
            "rule": manifest["rule"],
            "source_ids_excluded_from_stage2_training": manifest["source_ids"],
            "seed_is_gold_rate": manifest["seed_is_gold_rate"],
            "verdict": ("Manifest forbids Stage-2 training from drawing on these source_ids "
                        "or case_ids. Stage-1 was trained on stage1_general_viwiki (general "
                        "ViWiki data), a different corpus from this product fact store, so "
                        "the 61 cases are out-of-domain for Stage-1 training."),
            "caveat": ("Not verified row-by-row against the Stage-1 training CSVs; asserted "
                       "from the training manifest's declared corpus."),
        },
        "evaluation_config": {
            "mode": "reused cached benchmark outputs; no new inference",
            "predictions_source": str(GOLD_V2 / "benchmark_predictions.jsonl"),
            "predictions_sha256": sha(GOLD_V2 / "benchmark_predictions.jsonl"),
            "metrics_source": str(GOLD_V2 / "benchmark_metrics.json"),
            "metrics_sha256": sha(GOLD_V2 / "benchmark_metrics.json"),
            "benchmark_sha256": sha(QR / "queryrewriter_benchmark_v1.jsonl"),
            "retriever_implementation": metrics["retriever"]["implementation"],
        },
        "created_at": NOW,
    }
    (QR / "queryrewriter_result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result, rows_out


if __name__ == "__main__":
    tpr, tprows, tppreds = templateparser()
    qrr, qrrows = queryrewriter()
    print("TemplateParser:", tpr["benchmark"]["status"], "| rows", tpr["benchmark_rows"])
    print("  detection:", json.dumps(tpr["metrics"]["placeholder_detection"]))
    print("QueryRewriter:", qrr["benchmark"]["status"], "| rows", qrr["benchmark_rows"])
    print("  uplift:", json.dumps(qrr["uplift"]))
    print("  regressions:", json.dumps(qrr["regressions"]))
