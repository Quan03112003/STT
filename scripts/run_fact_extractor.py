"""Chạy thử riêng agent FACT EXTRACTOR — biên bản sự kiện theo góc thư ký.

    python scripts/run_fact_extractor.py data/mock/output_curator.json --json data/mock/output_facts.json

    python scripts/run_fact_extractor.py data/mock/test.json --curate
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.formatting import (  # noqa: E402
    Segment,
    dump_transcript,
    load_transcript,
    ms_to_mmss,
)
from src.agents.nodes.curator import curate_segments_sync  # noqa: E402
from src.agents.nodes.fact_extractor import ExtractedFact, extract_facts_sync  # noqa: E402
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED, CYAN, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[1m",
)

NHAN_LOAI = {
    "decision": "QUYẾT ĐỊNH",
    "commitment": "CAM KẾT",
    "open_question": "BỎ NGỎ",
    "risk": "RỦI RO",
    "info": "THÔNG TIN",
}


def show(facts: list[ExtractedFact], segments: list[Segment], canh_bao: list[str]) -> dict:
    by_id = {s.id: s for s in segments}
    print(f"\n{BOLD}BIÊN BẢN SỰ KIỆN{RESET}  {DIM}{len(facts)} mục{RESET}")
    theo_loai: dict[str, list[ExtractedFact]] = {}
    for f in facts:
        theo_loai.setdefault(f.type, []).append(f)

    for loai, ds in theo_loai.items():
        print(f"\n  {YELLOW}▸ {NHAN_LOAI.get(loai, loai)}{RESET}")
        for f in ds:
            han = f"  hạn {f.due_date}" if f.due_date else ""
            chu = f"  · {f.owner_name}" if f.owner_name else ""
            print(f"    • [{f.topic}] {f.content}{chu}{han}")
            for e in f.evidence:
                seg = by_id.get(e.segment_id)
                moc = ms_to_mmss(seg.start_ms) if seg else "?"
                print(f'      {DIM}{e.segment_id} | {moc}{RESET}  "{e.quote}"')

    if canh_bao:
        print(f"\n{RED}CẢNH BÁO{RESET}")
        for c in canh_bao:
            print(f"  ! {c}")

    return {"facts": len(facts), "warnings": len(canh_bao)}


def main() -> int:
    ap = argparse.ArgumentParser(description="Chạy thử agent Fact Extractor")
    ap.add_argument("file", help="File đầu vào (gốc, hoặc đầu ra Curator)")
    ap.add_argument("--curate", action="store_true", help="Chạy Curator trước")
    ap.add_argument("--json", dest="out", help="Ghi kết quả ra file JSON")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR, format="  ! %(message)s")

    if not supports_structured_output():
        print(f"{YELLOW}Provider ({describe_llm()}) không hỗ trợ structured output.{RESET}")
        return 1
    print(f"{DIM}LLM: {describe_llm()}{RESET}")

    tr = load_transcript(Path(args.file))
    segments = tr.segments
    nguon = "cuộc họp" if tr.source_type == "meeting" else "file MP3"
    print(
        f"\n{'=' * 74}\n{tr.title} — {len(segments)} đoạn / {len(tr.blocks)} block"
        f"\n{DIM}nguồn: {nguon} · id={tr.source_id}{RESET}\n{'=' * 74}"
    )

    if args.curate or not any(s.text_cleaned for s in segments):
        print(f"{DIM}  (chạy Curator trước…){RESET}")
        curate_segments_sync(segments, tr.blocks)

    t0 = time.perf_counter()
    facts, canh_bao = extract_facts_sync(segments, tr.blocks)
    elapsed = time.perf_counter() - t0

    st = show(facts, segments, canh_bao)
    print(f"\n{'-' * 74}\n{st['facts']} mục · {st['warnings']} cảnh báo · {elapsed:.1f}s")

    if args.out:
        payload = dump_transcript(tr)
        payload["facts"] = [f.model_dump() for f in facts]
        payload["fact_warnings"] = canh_bao
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nĐã ghi {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
