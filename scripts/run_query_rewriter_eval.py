"""Run QueryRewriter thật và lưu prediction để evaluation."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from src.agents.nodes.query_rewriter import rewrite_query


async def run_case(case: dict) -> dict:
    message = str(case.get("message", "")).strip()
    history = str(case.get("history", "")).strip()

    rewritten = await rewrite_query(
        message=message,
        history=history,
    )

    return {
        **case,
        "rewritten_query": rewritten,
    }


async def main_async(
    input_path: Path,
    output_path: Path,
) -> None:
    payload = json.loads(
        input_path.read_text(encoding="utf-8")
    )

    cases = payload.get("cases", [])

    results = []

    print(f"[QueryRewriter] Tổng cases: {len(cases)}")
    print()

    for index, case in enumerate(cases, start=1):
        case_id = case.get(
            "case_id",
            f"QR{index:03d}",
        )

        print(
            f"[{index}/{len(cases)}] "
            f"{case_id}"
        )

        print(
            "  Input :",
            case.get("message", ""),
        )

        result = await run_case(case)

        print(
            "  Output:",
            result["rewritten_query"],
        )

        print()

        results.append(result)

    output = {
        "evidence_tier": "model_prediction",
        "component": "QueryRewriter",
        "case_count": len(results),
        "cases": results,
    }

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    output_path.write_text(
        json.dumps(
            output,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print(
        "[OK] Saved:",
        output_path,
    )


def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--input",
        type=Path,
        default=Path(
            "data/evaluation/query_rewriter_cases.json"
        ),
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "data/evaluation/query_rewriter_predictions.json"
        ),
    )

    args = parser.parse_args()

    asyncio.run(
        main_async(
            args.input,
            args.output,
        )
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())