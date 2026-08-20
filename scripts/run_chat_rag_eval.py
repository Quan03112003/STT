"""Run ChatRAG thật bằng model hiện tại và lưu prediction."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from src.agents.nodes.rag_answer import generate_rag_answer


async def run_case(case: dict) -> dict:
    question = str(
        case.get("question", "")
    ).strip()

    facts_text = str(
        case.get("facts_text", "")
    ).strip()

    answer = await generate_rag_answer(
        query=question,
        facts_text=facts_text,
    )

    return {
        **case,
        "answer": answer.strip(),
    }


async def main_async(
    input_path: Path,
    output_path: Path,
) -> None:
    payload = json.loads(
        input_path.read_text(
            encoding="utf-8"
        )
    )

    cases = payload.get(
        "cases",
        [],
    )

    results: list[dict] = []

    print(
        f"[ChatRAG] Tổng cases: "
        f"{len(cases)}"
    )
    print()

    for index, case in enumerate(
        cases,
        start=1,
    ):
        case_id = case.get(
            "case_id",
            f"RAG{index:03d}",
        )

        print(
            f"[{index}/{len(cases)}] "
            f"{case_id}"
        )

        print(
            "  Question:",
            case.get(
                "question",
                "",
            ),
        )

        try:
            result = await run_case(
                case
            )

            print(
                "  Answer  :",
                result["answer"],
            )

        except Exception as exc:
            print(
                "  ERROR   :",
                exc,
            )

            result = {
                **case,
                "answer": "",
                "error": str(exc),
            }

        print()

        results.append(
            result
        )

    output = {
        "evidence_tier": (
            "model_prediction"
        ),
        "component": "ChatRAG",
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
            "data/evaluation/"
            "chat_rag_cases.json"
        ),
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "data/evaluation/"
            "chat_rag_predictions.json"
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
    raise SystemExit(
        main()
    )