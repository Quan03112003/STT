"""Run the leader-defined evaluation strategy and produce JSON plus Markdown tables."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from src.evaluation.metrics import (
    classification_metrics,
    curator_structure,
    evidence_metrics,
    field_mapper_metrics,
    highlighter_metrics,
    query_rewriter_metrics,
    rag_citation_metrics,
    stt_curator_metrics,
    template_parser_metrics,
    terminology_hallucination_metrics,
)

RULES: dict[str, list[tuple[str, str, float]]] = {
    "PhoWhisper": [("raw_wer", "lte", 0.20)],
    "Curator": [
        ("cleaned_wer", "lte", 0.18),
        ("wer_absolute_improvement", "gte", 0.0),
        ("one_to_one_mapping", "gte", 1.0),
        ("timestamp_integrity", "gte", 1.0),
        ("terminology_hallucination_rate", "lte", 0.02),
    ],
    "Analyst": [("segment_id_accuracy", "gte", 1.0), ("verbatim_quote_accuracy", "gte", 1.0)],
    "Critic": [("macro_f1", "gte", 0.80)],
    "FactExtractor": [("segment_id_accuracy", "gte", 1.0), ("verbatim_quote_accuracy", "gte", 1.0)],
    "FieldMapper": [("verbatim_match_rate", "gte", 0.80), ("normalization_accuracy", "gte", 0.90)],
    "TemplateFieldParser": [("labeling_accuracy", "gte", 0.90), ("type_classification_accuracy", "gte", 0.95)],
    "Highlighter": [
        ("human_label_coverage", "gte", 1.0),
        ("semantic_independence_rate", "gte", 0.90),
        ("budget_compliance", "gte", 1.0),
    ],
    "QueryRewriter": [("entity_recall", "gte", 0.95), ("standalone_query_rate", "gte", 0.90)],
    "ChatRAG": [("citation_precision", "gte", 0.95), ("claim_citation_coverage", "gte", 1.0)],
}


def _read_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]


def _evaluate(payload: dict[str, Any], root: Path) -> dict[str, Any]:
    results: dict[str, Any] = {}
    stt = payload.get("phowhisper_curator", {})
    if stt.get("human_reference"):
        results["PhoWhisper"] = stt_curator_metrics(
            stt["human_reference"], stt.get("text_raw", ""), stt.get("text_cleaned", "")
        )
    else:
        results["PhoWhisper"] = {"status": "BLOCKED", "reason": "missing_human_reference"}
    results["Curator"] = {
        **curator_structure(stt.get("segments_before", []), stt.get("segments_after", [])),
        **terminology_hallucination_metrics(
            stt.get("segments_after", []),
            _read_lines(root / "data/glossary.txt") + _read_lines(root / "data/tech_terms.txt"),
        ),
    }
    if stt.get("human_reference"):
        results["Curator"].update(
            cleaned_wer=results["PhoWhisper"]["cleaned_wer"],
            wer_absolute_improvement=results["PhoWhisper"]["wer_absolute_improvement"],
        )

    segments = payload.get("segments", [])
    results["Analyst"] = evidence_metrics(payload.get("analyst_cases", []), segments)
    critic = payload.get("critic_cases", [])
    results["Critic"] = classification_metrics(
        [str(item["expected"]) for item in critic], [str(item["predicted"]) for item in critic]
    )
    facts = payload.get("fact_extractor_cases", [])
    results["FactExtractor"] = evidence_metrics(facts, segments)
    results["FieldMapper"] = field_mapper_metrics(payload.get("field_mapper_cases", []))
    results["TemplateFieldParser"] = template_parser_metrics(payload.get("template_parser_cases", []))
    highlighter = payload.get("highlighter", {})
    results["Highlighter"] = highlighter_metrics(
        highlighter.get("cases", []), int(highlighter.get("source_duration_ms", 0))
    )
    results["QueryRewriter"] = query_rewriter_metrics(payload.get("query_rewriter_cases", []))
    results["ChatRAG"] = rag_citation_metrics(payload.get("rag_cases", []))
    evidence_tier = str(payload.get("evidence_tier", "model_prediction"))
    for metrics in results.values():
        metrics["evidence_tier"] = evidence_tier
    return results


def _status(component: str, metrics: dict[str, Any]) -> str:
    if metrics.get("status") == "BLOCKED" or metrics.get("case_count") == 0:
        return "BLOCKED"
    rules = RULES[component]
    if any(metric not in metrics for metric, _, _ in rules):
        return "BLOCKED"
    if component == "Highlighter" and metrics.get("human_label_coverage", 0.0) < 1.0:
        return "BLOCKED"
    passed = all(
        metrics[metric] >= threshold if operator == "gte" else metrics[metric] <= threshold
        for metric, operator, threshold in rules
    )
    if not passed:
        return "FAIL"
    return "PASS" if metrics.get("evidence_tier") == "human_gold" else "PROVISIONAL"


def _markdown(results: dict[str, Any]) -> str:
    lines = [
        "# Bảng đánh giá theo Evaluation Strategy",
        "",
        "| Thành phần | Dataset | Metric | Kết quả | Ngưỡng | Trạng thái |",
        "|---|---|---|---:|---:|---|",
    ]
    for component, metrics in results.items():
        status = _status(component, metrics)
        dataset = str(metrics.get("evidence_tier", "chưa đủ"))
        for metric, operator, threshold in RULES[component]:
            actual = metrics.get(metric)
            actual_text = "—" if actual is None else f"{actual:.4f}"
            symbol = "≥" if operator == "gte" else "≤"
            lines.append(
                f"| {component} | {dataset} | `{metric}` | {actual_text} | {symbol} {threshold:.2f} | **{status}** |"
            )
    lines.extend(
        [
            "",
            "> `BLOCKED` nghĩa là thiếu human ground truth hoặc chưa có case; không được diễn giải thành model fail.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("eval/results/current"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    payload = json.loads(args.input.read_text(encoding="utf-8"))
    results = _evaluate(payload, root)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "metrics.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (args.output / "BANG_DANH_GIA.md").write_text(_markdown(results), encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
