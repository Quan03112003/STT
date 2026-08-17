"""Run QueryRewriter and ChatRAG on the Evaluation Strategy smoke cases."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from dotenv import load_dotenv

from src.agents.nodes.query_rewriter import rewrite_query
from src.agents.nodes.rag_answer import generate_rag_answer


async def run(input_path: Path) -> dict:
    cases = json.loads(input_path.read_text(encoding="utf-8"))
    query_rows = []
    rag_rows = []
    for case in cases:
        rewritten = await rewrite_query(case["message"], case.get("history", ""))
        answer = await generate_rag_answer(rewritten, "\n".join(case["facts"]))
        query_rows.append(
            {
                "case_id": case["case_id"],
                "rewritten_query": rewritten,
                "required_entities": case["required_entities"],
            }
        )
        rag_rows.append(
            {
                "case_id": case["case_id"],
                "question": rewritten,
                "answer": answer,
                "contexts": case["facts"],
                "allowed_fact_ids": case["allowed_fact_ids"],
                "reference": case["reference"],
            }
        )
    return {"query_rewriter_cases": query_rows, "rag_cases": rag_rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    payload = asyncio.run(run(args.input))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
