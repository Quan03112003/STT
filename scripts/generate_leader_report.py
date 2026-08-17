"""Sinh bảng kết quả cuối theo đúng format leader yêu cầu.

Ví dụ Windows CMD:

python -m scripts.generate_leader_report ^
  --metrics eval\results\meeting_real_001\metrics.json ^
  --metrics eval\results\meeting_real_002\metrics.json ^
  --semantic data\evaluation\leader_semantic_labels.json ^
  --field-mapper eval\results\field_mapper_predictions.json ^
  --template-parser eval\results\template_parser_predictions.json ^
  --langfuse eval\results\langfuse_traces.json ^
  --output eval\results\LEADER_FINAL_REPORT.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import fmean
from typing import Any

from src.evaluation.leader_metrics import (
    langfuse_summary,
    mean_available,
    rag_semantic_metrics,
    structural_integrity_score,
)


def load_json(path: Path | None, default: Any) -> Any:
    if path is None or not path.exists():
        return default

    return json.loads(
        path.read_text(
            encoding="utf-8"
        )
    )


def component_rows(
    metric_rows: list[dict[str, Any]],
    component: str,
) -> list[dict[str, Any]]:
    return [
        row[component]
        for row in metric_rows
        if isinstance(
            row.get(component),
            dict,
        )
    ]


def mean_metric(
    metric_rows: list[dict[str, Any]],
    component: str,
    metric: str,
    *,
    require_cases: bool = False,
) -> float | None:
    values: list[float] = []

    for metrics in component_rows(
        metric_rows,
        component,
    ):
        if metrics.get("status") == "BLOCKED":
            continue

        if (
            require_cases
            and int(
                metrics.get(
                    "case_count",
                    0,
                )
            )
            <= 0
        ):
            continue

        value = metrics.get(metric)

        if isinstance(
            value,
            (int, float),
        ):
            values.append(
                float(value)
            )

    return (
        fmean(values)
        if values
        else None
    )


def highlighter_semantic_metric(
    metric_rows: list[dict[str, Any]],
) -> float | None:
    values: list[float] = []

    for metrics in component_rows(
        metric_rows,
        "Highlighter",
    ):
        if int(
            metrics.get(
                "case_count",
                0,
            )
        ) <= 0:
            continue

        coverage = metrics.get(
            "human_label_coverage"
        )

        if (
            not isinstance(
                coverage,
                (int, float),
            )
            or float(coverage) <= 0
        ):
            continue

        value = metrics.get(
            "semantic_independence_rate"
        )

        if isinstance(
            value,
            (int, float),
        ):
            values.append(
                float(value)
            )

    return (
        fmean(values)
        if values
        else None
    )


def curator_structural_metric(
    metric_rows: list[dict[str, Any]],
) -> float | None:
    scores = [
        structural_integrity_score(
            metrics
        )
        for metrics in component_rows(
            metric_rows,
            "Curator",
        )
    ]

    return mean_available(
        scores
    )


def fmt_percent(
    value: float | None,
) -> str:
    return (
        "BLOCKED"
        if value is None
        else f"{value * 100:.2f}%"
    )


def fmt_pp(
    value: float | None,
) -> str:
    return (
        "BLOCKED"
        if value is None
        else f"{value * 100:.2f} pp"
    )


def fmt_ms(
    value: float | None,
) -> str:
    return (
        "BLOCKED"
        if value is None
        else f"{value:.0f} ms"
    )


def fmt_count(
    value: int | None,
) -> str:
    return (
        "BLOCKED"
        if value is None
        else str(value)
    )


def build_report(
    metric_rows: list[dict[str, Any]],
    semantic: dict[str, Any],
    langfuse_traces: list[dict[str, Any]],
    field_mapper_result: dict[str, Any],
    template_parser_result: dict[str, Any],
) -> str:

    # ========================================================
    # PHOWHISPER
    # ========================================================

    raw_wer = mean_metric(
        metric_rows,
        "PhoWhisper",
        "raw_wer",
    )

    # ========================================================
    # CURATOR
    # ========================================================

    cleaned_wer = mean_metric(
        metric_rows,
        "Curator",
        "cleaned_wer",
    )

    improvement = mean_metric(
        metric_rows,
        "Curator",
        "wer_absolute_improvement",
    )

    structural = curator_structural_metric(
        metric_rows
    )

    hallucination = mean_metric(
        metric_rows,
        "Curator",
        "terminology_hallucination_rate",
    )

    # ========================================================
    # QUERY REWRITER
    # ========================================================

    independent = mean_metric(
        metric_rows,
        "QueryRewriter",
        "standalone_query_rate",
        require_cases=True,
    )

    entity = mean_metric(
        metric_rows,
        "QueryRewriter",
        "entity_recall",
        require_cases=True,
    )

    # ========================================================
    # CHAT RAG
    # ========================================================

    citation_precision = mean_metric(
        metric_rows,
        "ChatRAG",
        "citation_precision",
        require_cases=True,
    )

    citation_coverage = mean_metric(
        metric_rows,
        "ChatRAG",
        "claim_citation_coverage",
        require_cases=True,
    )

    rag_semantic = rag_semantic_metrics(
        semantic.get(
            "rag_cases",
            [],
        )
    )

    # ========================================================
    # ANALYST / CRITIC
    # ========================================================

    analyst_tier1 = mean_metric(
        metric_rows,
        "Analyst",
        "segment_id_accuracy",
        require_cases=True,
    )

    analyst_tier2 = mean_metric(
        metric_rows,
        "Analyst",
        "verbatim_quote_accuracy",
        require_cases=True,
    )

    analyst_critic = semantic.get(
        "analyst_critic",
        {},
    )

    tier1 = analyst_critic.get(
        "tier1_pass_rate"
    )

    tier2 = analyst_critic.get(
        "tier2_pass_rate"
    )

    if not isinstance(
        tier1,
        (int, float),
    ):
        tier1 = analyst_tier1

    if not isinstance(
        tier2,
        (int, float),
    ):
        tier2 = analyst_tier2

    tier3 = analyst_critic.get(
        "tier3_accuracy"
    )

    macro_f1 = analyst_critic.get(
        "macro_f1"
    )

    if not isinstance(
        tier3,
        (int, float),
    ):
        tier3 = mean_metric(
            metric_rows,
            "Critic",
            "accuracy",
            require_cases=True,
        )

    if not isinstance(
        macro_f1,
        (int, float),
    ):
        macro_f1 = mean_metric(
            metric_rows,
            "Critic",
            "macro_f1",
            require_cases=True,
        )

    # ========================================================
    # FIELD MAPPER
    # ========================================================

    field_verbatim = (
        field_mapper_result.get(
            "verbatim_match_rate"
        )
    )

    field_normalization = (
        field_mapper_result.get(
            "normalization_accuracy"
        )
    )

    if not isinstance(
        field_verbatim,
        (int, float),
    ):
        field_verbatim = mean_metric(
            metric_rows,
            "FieldMapper",
            "verbatim_match_rate",
            require_cases=True,
        )

    if not isinstance(
        field_normalization,
        (int, float),
    ):
        field_normalization = mean_metric(
            metric_rows,
            "FieldMapper",
            "normalization_accuracy",
            require_cases=True,
        )

    # ========================================================
    # TEMPLATE FIELD PARSER
    # Ưu tiên benchmark riêng.
    # ========================================================

    parser_label = (
        template_parser_result.get(
            "labeling_accuracy"
        )
    )

    parser_type = (
        template_parser_result.get(
            "type_classification_accuracy"
        )
    )

    if not isinstance(
        parser_label,
        (int, float),
    ):
        parser_label = mean_metric(
            metric_rows,
            "TemplateFieldParser",
            "labeling_accuracy",
            require_cases=True,
        )

    if not isinstance(
        parser_type,
        (int, float),
    ):
        parser_type = mean_metric(
            metric_rows,
            "TemplateFieldParser",
            "type_classification_accuracy",
            require_cases=True,
        )

    # ========================================================
    # HIGHLIGHTER
    # ========================================================

    semantic_highlighter = (
        semantic.get(
            "highlighter",
            {},
        ).get(
            "semantic_independence_rate"
        )
    )

    if not isinstance(
        semantic_highlighter,
        (int, float),
    ):
        semantic_highlighter = (
            highlighter_semantic_metric(
                metric_rows
            )
        )

    budget = mean_metric(
        metric_rows,
        "Highlighter",
        "budget_compliance",
        require_cases=True,
    )

    # ========================================================
    # LANGFUSE
    # ========================================================

    langfuse = langfuse_summary(
        langfuse_traces
    )

    # ========================================================
    # REPORT
    # ========================================================

    lines = [
        "# 📊 BẢNG KẾT QUẢ EVALUATION THEO YÊU CẦU LEADER",
        "",
        "> **BLOCKED** = chưa đủ ground truth / semantic label / trace thật.",
        "",
        "```text",

        "PHOWHISPER",
        f"WER Raw                 {fmt_percent(raw_wer)}",
        "",

        "CURATOR",
        f"WER Cleaned             {fmt_percent(cleaned_wer)}",
        f"WER Improvement         {fmt_pp(improvement)}",
        f"Structural Integrity    {fmt_percent(structural)}",
        f"Hallucinated Term Rate  {fmt_percent(hallucination)}",
        "",

        "QUERY REWRITER",
        f"Independent Query Acc   {fmt_percent(independent)}",
        f"Entity Preservation     {fmt_percent(entity)}",
        "",

        "CHAT RAG",
        f"Faithfulness            {fmt_percent(rag_semantic['faithfulness'])}",
        f"Citation Precision      {fmt_percent(citation_precision)}",
        f"Citation Coverage       {fmt_percent(citation_coverage)}",
        f"Unsupported Claim Rate  {fmt_percent(rag_semantic['unsupported_claim_rate'])}",
        "",

        "ANALYST / CRITIC",
        f"Tier 1 Pass Rate        {fmt_percent(tier1)}",
        f"Tier 2 Pass Rate        {fmt_percent(tier2)}",
        f"Tier 3 Accuracy         {fmt_percent(tier3)}",
        f"Macro F1                {fmt_percent(macro_f1)}",
        "",

        "FIELD MAPPER",
        f"Verbatim Match Rate     {fmt_percent(field_verbatim)}",
        f"Normalization Accuracy  {fmt_percent(field_normalization)}",
        "",

        "TEMPLATE FIELD PARSER",
        f"Labeling Accuracy       {fmt_percent(parser_label)}",
        f"Type Accuracy           {fmt_percent(parser_type)}",
        "",

        "HIGHLIGHTER",
        f"Semantic Independence   {fmt_percent(semantic_highlighter)}",
        f"Budget Compliance       {fmt_percent(budget)}",
        "",

        "LANGFUSE",
        f"Trace count             {fmt_count(langfuse['trace_count'])}",
        f"Failed traces           {fmt_count(langfuse['failed_traces'])}",
        f"p95 LLM latency         {fmt_ms(langfuse['p95_llm_latency_ms'])}",

        "```",
        "",
        "## 📌 Evidence Coverage",
        "",
        f"- **Files metrics:** {len(metric_rows)}",
        f"- **RAG claims có semantic label:** {rag_semantic['labeled_claim_count']}",
        f"- **FieldMapper cases:** {field_mapper_result.get('case_count', 'BLOCKED')}",
        f"- **TemplateFieldParser cases:** {template_parser_result.get('case_count', 'BLOCKED')}",
        f"- **Langfuse traces:** {fmt_count(langfuse['trace_count'])}",
        "",
    ]

    return "\n".join(
        lines
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--metrics",
        type=Path,
        action="append",
        required=True,
        help=(
            "Có thể truyền nhiều lần, "
            "mỗi file là một metrics.json."
        ),
    )

    parser.add_argument(
        "--semantic",
        type=Path,
        help="Human/judge semantic labels.",
    )

    parser.add_argument(
        "--field-mapper",
        type=Path,
        help=(
            "Kết quả benchmark FieldMapper, "
            "ví dụ "
            "eval/results/field_mapper_predictions.json"
        ),
    )

    parser.add_argument(
        "--template-parser",
        type=Path,
        help=(
            "Kết quả benchmark TemplateFieldParser, "
            "ví dụ "
            "eval/results/template_parser_predictions.json"
        ),
    )

    parser.add_argument(
        "--langfuse",
        type=Path,
        help="JSON traces export từ Langfuse.",
    )

    parser.add_argument(
        "--output",
        type=Path,
        required=True,
    )

    args = parser.parse_args()

    # ========================================================
    # LOAD METRICS
    # ========================================================

    metric_rows = [
        load_json(
            path,
            {},
        )
        for path in args.metrics
    ]

    # ========================================================
    # LOAD SEMANTIC LABELS
    # ========================================================

    semantic = load_json(
        args.semantic,
        {},
    )

    # ========================================================
    # LOAD FIELD MAPPER RESULT
    # ========================================================

    field_mapper_result = load_json(
        args.field_mapper,
        {},
    )

    if not isinstance(
        field_mapper_result,
        dict,
    ):
        field_mapper_result = {}

    # ========================================================
    # LOAD TEMPLATE FIELD PARSER RESULT
    # ========================================================

    template_parser_result = load_json(
        args.template_parser,
        {},
    )

    if not isinstance(
        template_parser_result,
        dict,
    ):
        template_parser_result = {}

    # ========================================================
    # LOAD LANGFUSE
    # ========================================================

    langfuse_payload = load_json(
        args.langfuse,
        [],
    )

    if isinstance(
        langfuse_payload,
        dict,
    ):
        langfuse_traces = (
            langfuse_payload.get(
                "traces",
                [],
            )
        )
    else:
        langfuse_traces = (
            langfuse_payload
        )

    if not isinstance(
        langfuse_traces,
        list,
    ):
        langfuse_traces = []

    # ========================================================
    # BUILD REPORT
    # ========================================================

    report = build_report(
        metric_rows,
        semantic,
        langfuse_traces,
        field_mapper_result,
        template_parser_result,
    )

    # ========================================================
    # WRITE REPORT
    # ========================================================

    args.output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    args.output.write_text(
        report,
        encoding="utf-8",
    )

    print(
        args.output
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(
        main()
    )