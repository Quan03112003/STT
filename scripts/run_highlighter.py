"""Chạy thử riêng agent HIGHLIGHTER — chọn các đoạn đáng nghe lại.

    python scripts/run_highlighter.py data/mock/output_critic.json --json data/mock/output_highlight.json

Đầu vào là file đầu ra của Critic (hoặc Analyst). Đầu ra thêm khối `highlights` và câu lệnh
ffmpeg để cắt file gốc.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.formatting import dump_transcript, load_transcript, ms_to_mmss  # noqa: E402
from src.agents.nodes.analyst import Summary  # noqa: E402
from src.agents.nodes.highlighter import (  # noqa: E402
    Highlight,
    ffmpeg_command,
    pick_highlights_sync,
)
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED, CYAN, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[1m",
)


def show(highlights: list[Highlight], segments, tong_ms: int) -> int:
    by_id = {s.id: s for s in segments}
    tong_hl = sum(h.duration_ms for h in highlights)

    print(f"\n{BOLD}CÁC ĐOẠN ĐÁNG NGHE{RESET}  {DIM}(theo dòng thời gian){RESET}")
    for h in highlights:
        sao = "★" * h.importance + "☆" * (5 - h.importance)
        print(
            f"\n  {CYAN}{ms_to_mmss(h.start_ms)} → {ms_to_mmss(h.end_ms)}{RESET}"
            f"  {DIM}({h.duration_ms / 1000:.0f}s){RESET}  {YELLOW}{sao}{RESET}"
        )
        print(f"    {BOLD}{h.label}{RESET}")
        for sid in h.segment_ids:
            s = by_id[sid]
            ai = f"{s.speaker_label}: " if s.speaker_label else ""
            print(f"      {DIM}{sid}{RESET} {ai}{s.text[:78]}")
    return tong_hl


def main() -> int:
    ap = argparse.ArgumentParser(description="Chạy thử agent Highlighter")
    ap.add_argument("file", help="File đầu ra của Critic hoặc Analyst")
    ap.add_argument("--json", dest="out", help="Ghi kết quả ra file JSON")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR, format="  ! %(message)s")

    if not supports_structured_output():
        print(f"{YELLOW}Provider ({describe_llm()}) không hỗ trợ structured output.{RESET}")
        return 1
    print(f"{DIM}LLM: {describe_llm()}{RESET}")

    raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if "summary" not in raw:
        print(f"{RED}File chưa có khối `summary` — chạy run_analyst.py trước.{RESET}")
        return 1

    tr = load_transcript(Path(args.file))
    summary = Summary.model_validate(raw["summary"])
    tong_ms = tr.total_duration_sec * 1000

    print(
        f"\n{'=' * 74}\n{tr.title}"
        f"\n{DIM}dài {tr.total_duration_sec // 60} phút · {len(tr.segments)} đoạn · "
        f"{len(summary.items)} ý đã kiểm chứng{RESET}\n{'=' * 74}"
    )

    t0 = time.perf_counter()
    highlights, canh_bao = pick_highlights_sync(
        summary, tr.segments, tr.blocks, tr.total_duration_sec
    )
    elapsed = time.perf_counter() - t0

    tong_hl = show(highlights, tr.segments, tong_ms)

    if canh_bao:
        print(f"\n{YELLOW}GHI CHÚ{RESET}")
        for c in canh_bao:
            print(f"  ! {c}")

    ty_le = (tong_hl / tong_ms * 100) if tong_ms else 0
    print(
        f"\n{'-' * 74}\n"
        f"{len(highlights)} đoạn · tổng {tong_hl / 1000:.0f}s "
        f"({GREEN}{ty_le:.1f}%{RESET} của {tong_ms // 60000} phút gốc) · {elapsed:.1f}s"
    )

    src = f"audio/.../{tr.source_id}/source.mp3"
    cmd = ffmpeg_command(highlights, src, "highlight.mp3")
    if cmd:
        print(f"\n{BOLD}LỆNH CẮT FILE GỐC{RESET}\n{DIM}{cmd[:300]}…{RESET}")

    if args.out:
        payload = dump_transcript(tr)
        payload["summary"] = raw["summary"]
        payload["critique"] = raw.get("critique", [])
        payload["highlights"] = [h.model_dump() for h in highlights]
        payload["highlight_warnings"] = canh_bao
        payload["ffmpeg_command"] = cmd
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nĐã ghi {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
