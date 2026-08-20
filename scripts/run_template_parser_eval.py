"""Benchmark TemplateFieldParser labeling + field type."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agents.nodes.template_parser import TemplateFieldParser
from src.evaluation.metrics import template_parser_metrics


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
            "template_parser_cases.json không có case nào"
        )

    field_keys = {
        str(case["field_key"])
        for case in cases
    }

    parser = TemplateFieldParser()

    predictions = (
        await parser._doan_nhan_va_kieu(
            field_keys
        )
    )

    by_key = {
        item.field_key: item
        for item in predictions
    }

    outputs: list[dict] = []

    print(
        f"[TemplateFieldParser] "
        f"Tổng cases: {len(cases)}"
    )
    print()

    for index, case in enumerate(
        cases,
        start=1,
    ):
        field_key = str(
            case["field_key"]
        )

        predicted = by_key.get(
            field_key
        )

        if predicted is None:
            predicted_label = ""
            predicted_type = ""
        else:
            predicted_label = (
                predicted.label
            )

            predicted_type = (
                predicted.field_type
            )

        output = {
            "field_key": field_key,

            "expected_label": str(
                case.get(
                    "expected_label",
                    "",
                )
            ),

            "predicted_label": (
                predicted_label
            ),

            "expected_type": str(
                case.get(
                    "expected_type",
                    "",
                )
            ),

            "predicted_type": (
                predicted_type
            ),
        }

        outputs.append(
            output
        )

        print(
            f"[{index}/{len(cases)}] "
            f"{field_key}"
        )

        print(
            "  Expected label:",
            output[
                "expected_label"
            ],
        )

        print(
            "  Pred label    :",
            output[
                "predicted_label"
            ],
        )

        print(
            "  Expected type :",
            output[
                "expected_type"
            ],
        )

        print(
            "  Pred type     :",
            output[
                "predicted_type"
            ],
        )

        print()

    metrics = (
        template_parser_metrics(
            outputs
        )
    )

    result = {
        "component": (
            "TemplateFieldParser"
        ),

        "evidence_tier": (
            "human_gold"
        ),

        "case_count": (
            len(outputs)
        ),

        "labeling_accuracy": (
            metrics[
                "labeling_accuracy"
            ]
        ),

        "type_classification_accuracy": (
            metrics[
                "type_classification_accuracy"
            ]
        ),

        "cases": (
            outputs
        ),
    }

    args.output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    args.output.write_text(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print(
        "=" * 60
    )

    print(
        "Labeling Accuracy : "
        f"{metrics['labeling_accuracy'] * 100:.2f}%"
    )

    print(
        "Type Accuracy     : "
        f"{metrics['type_classification_accuracy'] * 100:.2f}%"
    )

    print(
        "Saved            :",
        args.output,
    )

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--input",
        type=Path,
        default=Path(
            "data/evaluation/"
            "template_parser_cases.json"
        ),
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "eval/results/"
            "template_parser_predictions.json"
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