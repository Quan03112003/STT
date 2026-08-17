"""Merge QueryRewriter/ChatRAG predictions into an existing strategy case."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("strategy", type=Path)
    parser.add_argument("rag", type=Path)
    args = parser.parse_args()
    strategy = json.loads(args.strategy.read_text(encoding="utf-8"))
    rag = json.loads(args.rag.read_text(encoding="utf-8"))
    strategy["query_rewriter_cases"] = rag["query_rewriter_cases"]
    strategy["rag_cases"] = rag["rag_cases"]
    args.strategy.write_text(json.dumps(strategy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
