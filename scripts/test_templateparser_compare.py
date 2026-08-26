"""Compare DeepSeek and Qwen V5 using one real PlaceholderScanner pass."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agents.nodes.template_parser import TemplateFieldParser
from src.config import get_settings


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("docx", type=Path)
    args = ap.parse_args()
    os.environ.update(ENABLE_HEURISTIC_TEMPLATE_PARSE="true", TEMPLATE_PARSER_COMPARE="true")
    get_settings.cache_clear()
    fields, report = asyncio.run(
        TemplateFieldParser().phan_tich_compare(args.docx.read_bytes(), source_file=args.docx.name)
    )
    if report is None:
        print("No heuristic candidates (Jinja template or empty scan).")
        return
    payload = {
        "source_file": report.source_file,
        "active_backend": report.active_backend,
        "summary": report.summary,
        "candidates": report.candidates,
        "active_fields": [f.field_key for f in fields],
    }
    out = Path("tmp")
    out.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    jp, cp = out / f"templateparser_compare_{stamp}.json", out / f"templateparser_compare_{stamp}.csv"
    jp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with cp.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["index", "previous_line", "context_before", "raw", "context_after", "deepseek", "qwen_v5", "difference"]
        )
        for row in report.candidates:
            inp = row["input"]
            diff = ",".join(k for k, v in row["diff"].items() if v) or "NONE"
            writer.writerow(
                [
                    row["candidate_index"],
                    inp["previous_line"],
                    inp["context_before"],
                    inp["raw"],
                    inp["context_after"],
                    json.dumps(row["deepseek"], ensure_ascii=False),
                    json.dumps(row["qwen_v5"], ensure_ascii=False),
                    diff,
                ]
            )
            print(
                f"\n{'=' * 60}\nCandidate {row['candidate_index']}\n{'=' * 60}\n{json.dumps(row, ensure_ascii=False, indent=2)}"
            )
    print(f"\nJSON: {jp}\nCSV : {cp}")


if __name__ == "__main__":
    main()
