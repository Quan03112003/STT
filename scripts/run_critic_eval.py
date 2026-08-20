"""Benchmark Critic Tier 3 bằng đúng production critique()."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from src.agents.formatting import Segment
from src.agents.nodes.analyst import (
    BlockTopic,
    Evidence,
    Summary,
    SummaryItem,
)
from src.agents.nodes.critic import critique
from src.evaluation.metrics import classification_metrics


VALID_LABELS = {
    "supported",
    "partial",
    "unsupported",
}


def _load_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(
            f"Không tìm thấy file: {path}"
        )

    return json.loads(
        path.read_text(
            encoding="utf-8"
        )
    )


def _build_case(
    case: dict,
) -> tuple[Summary, list[Segment]]:
    """
    Dựng đúng input mà production Critic đang dùng.

    Tier 1:
        segment_id = S0 tồn tại.

    Tier 2:
        quote == text_cleaned.

    Như vậy benchmark tập trung vào Tier 3.
    """

    case_id = str(
        case["case_id"]
    )

    claim = str(
        case["claim"]
    ).strip()

    evidence_text = str(
        case["evidence"]
    ).strip()

    segment = Segment(
        id="S0",
        start_ms=0,
        end_ms=10_000,
        text_raw=evidence_text,
        text_cleaned=evidence_text,
        speaker_label=None,
        speaker_user_id=None,
        block_id="B1",
        confidence=None,
    )

    evidence = Evidence(
        segment_id="S0",
        quote=evidence_text,
    )

    item = SummaryItem(
        topic=f"Critic Eval {case_id}",
        content=claim,
        evidence=[evidence],
    )

    block_topic = BlockTopic(
        block_id="B1",
        topics="Đánh giá Critic Tier 3",
    )

    summary = Summary(
        overview=(
            f"Evaluation case {case_id}"
        ),
        block_topics=[
            block_topic
        ],
        items=[
            item
        ],
    )

    return (
        summary,
        [segment],
    )


async def _run_case(
    case: dict,
) -> dict:
    expected = str(
        case.get(
            "expected_verdict",
            "",
        )
    ).strip().casefold()

    if expected not in VALID_LABELS:
        raise ValueError(
            f"{case.get('case_id')}: "
            "expected_verdict không hợp lệ: "
            f"{expected}"
        )

    summary, segments = (
        _build_case(
            case
        )
    )

    (
        _summary_after,
        critiques,
    ) = await critique(
        summary,
        segments,
    )

    if len(critiques) != 1:
        raise RuntimeError(
            f"{case.get('case_id')}: "
            f"expected 1 critique, "
            f"got {len(critiques)}"
        )

    result = critiques[0]

    predicted = str(
        result.verdict
    ).strip().casefold()

    if predicted == "drop":
        raise RuntimeError(
            f"{case.get('case_id')}: "
            "Tier 1/2 bị DROP: "
            f"{result.reason}"
        )

    return {
        **case,

        "predicted_verdict": (
            predicted
        ),

        "correct": (
            predicted
            == expected
        ),

        "confidence": (
            result.confidence
        ),

        "reason": (
            result.reason
        ),

        "curator_nghi_ngo": (
            result.curator_nghi_ngo
        ),

        "evidence_bo": (
            result.evidence_bo
        ),
    }


def _update_semantic_labels(
    path: Path,
    *,
    accuracy: float,
    macro_f1: float,
) -> None:
    """
    Ghi kết quả Tier 3 vào
    leader_semantic_labels.json.

    generate_leader_report.py
    sẽ đọc trực tiếp 2 giá trị này.
    """

    if path.exists():
        payload = _load_json(
            path
        )
    else:
        payload = {}

    analyst_critic = (
        payload.setdefault(
            "analyst_critic",
            {},
        )
    )

    analyst_critic[
        "tier3_accuracy"
    ] = accuracy

    analyst_critic[
        "macro_f1"
    ] = macro_f1

    analyst_critic.setdefault(
        "tier1_pass_rate",
        None,
    )

    analyst_critic.setdefault(
        "tier2_pass_rate",
        None,
    )

    payload.setdefault(
        "rag_cases",
        [],
    )

    payload.setdefault(
        "highlighter",
        {
            "semantic_independence_rate": (
                None
            )
        },
    )

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


async def main_async(
    args: argparse.Namespace,
) -> int:
    payload = _load_json(
        args.input
    )

    cases = payload.get(
        "cases",
        [],
    )

    if not cases:
        raise ValueError(
            "critic_cases.json "
            "không có case nào"
        )

    expected: list[str] = []
    predicted: list[str] = []

    results: list[dict] = []

    print(
        "[Critic Tier 3] "
        f"Tổng cases: {len(cases)}"
    )

    print()

    for index, case in enumerate(
        cases,
        start=1,
    ):
        case_id = case.get(
            "case_id",
            f"CR{index:03d}",
        )

        gold = str(
            case.get(
                "expected_verdict",
                "",
            )
        ).casefold()

        print(
            f"[{index}/{len(cases)}] "
            f"{case_id}"
        )

        print(
            "  Gold :",
            gold,
        )

        print(
            "  Claim:",
            case.get(
                "claim",
                "",
            ),
        )

        try:
            result = (
                await _run_case(
                    case
                )
            )

        except Exception as exc:
            print(
                "  ERROR:",
                exc,
            )

            result = {
                **case,

                "predicted_verdict": (
                    "error"
                ),

                "correct": False,

                "error": str(
                    exc
                ),
            }

        print(
            "  Pred :",
            result.get(
                "predicted_verdict"
            ),
        )

        print(
            "  Match:",
            result.get(
                "correct"
            ),
        )

        if result.get(
            "reason"
        ):
            print(
                "  Why  :",
                result[
                    "reason"
                ],
            )

        print()

        pred = str(
            result.get(
                "predicted_verdict",
                "",
            )
        ).casefold()

        if (
            pred in VALID_LABELS
            and gold in VALID_LABELS
        ):
            expected.append(
                gold
            )

            predicted.append(
                pred
            )

        results.append(
            result
        )

    # ========================================================
    # CLASSIFICATION METRICS
    # ========================================================

    metrics = (
        classification_metrics(
            expected,
            predicted,
        )
    )

    accuracy = float(
        metrics["accuracy"]
    )

    macro_f1 = float(
        metrics["macro_f1"]
    )

    # ========================================================
    # SAVE RESULT
    # ========================================================

    output = {
        "component": "Critic",

        "evidence_tier": (
            "human_gold"
        ),

        "case_count": (
            len(cases)
        ),

        "scored_case_count": (
            len(expected)
        ),

        "accuracy": (
            accuracy
        ),

        "macro_f1": (
            macro_f1
        ),

        "confusion_matrix": (
            metrics[
                "confusion_matrix"
            ]
        ),

        "per_label": (
            metrics[
                "per_label"
            ]
        ),

        "cases": (
            results
        ),
    }

    args.output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    args.output.write_text(
        json.dumps(
            output,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # ========================================================
    # UPDATE LEADER LABELS
    # ========================================================

    if args.semantic:
        _update_semantic_labels(
            args.semantic,
            accuracy=accuracy,
            macro_f1=macro_f1,
        )

    # ========================================================
    # TERMINAL SUMMARY
    # ========================================================

    print(
        "=" * 60
    )

    print(
        "Tier 3 Accuracy : "
        f"{accuracy * 100:.2f}%"
    )

    print(
        "Macro F1        : "
        f"{macro_f1 * 100:.2f}%"
    )

    print(
        "Scored cases    : "
        f"{len(expected)}/"
        f"{len(cases)}"
    )

    print(
        "Saved           :",
        args.output,
    )

    if args.semantic:
        print(
            "Updated labels  :",
            args.semantic,
        )

    return 0


def main() -> int:
    parser = (
        argparse.ArgumentParser(
            description=__doc__
        )
    )

    parser.add_argument(
        "--input",
        type=Path,
        default=Path(
            "data/evaluation/"
            "critic_cases.json"
        ),
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "eval/results/"
            "critic_predictions.json"
        ),
    )

    parser.add_argument(
        "--semantic",
        type=Path,
        default=Path(
            "data/evaluation/"
            "leader_semantic_labels.json"
        ),
    )

    args = parser.parse_args()

    return asyncio.run(
        main_async(
            args
        )
    )


if __name__ == "__main__":
    raise SystemExit(
        main()
    )