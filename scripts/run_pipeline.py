"""Chạy TOÀN BỘ pipeline 4 agent qua LangGraph: Curator → Analyst → Critic → Highlighter.

    python scripts/run_pipeline.py data/mock/test.json --json data/mock/output_pipeline.json

Đây là cách production thật sự dùng — RQ worker sẽ gọi `run_meeting_pipeline()` y hệt hàm
này gọi. Các script `run_curator.py`/`run_analyst.py`/`run_critic.py`/`run_highlighter.py`
vẫn giữ lại để debug từng agent riêng lẻ khi cần (đúng yêu cầu ban đầu: "làm từng agent để
xem kết quả từng con hoạt động thế nào rồi nối vào").
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.formatting import load_transcript, ms_to_mmss  # noqa: E402
from src.agents.meeting_graph import run_meeting_pipeline  # noqa: E402
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED, CYAN, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[1m",
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Chạy đủ 4 agent qua LangGraph (Curator→Analyst→Critic→Highlighter)")
    ap.add_argument("file", help="File transcript đầu vào (định dạng của Tiến)")
    ap.add_argument("--json", dest="out", help="Ghi kết quả cuối cùng ra file JSON")
    ap.add_argument(
        "--trace-dir",
        default="data/mock/trace",
        help="Thư mục ghi kết quả SAU MỖI AGENT (01_curator.json, 02_analyst.json...). "
        "Đặt rỗng để tắt.",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="Hiện log của từng agent")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING, format="  ! %(message)s"
    )

    if not supports_structured_output():
        print(f"{YELLOW}Provider ({describe_llm()}) không hỗ trợ structured output.{RESET}")
        return 1

    tr = load_transcript(Path(args.file))
    by_id = {s.id: s for s in tr.segments}
    print(f"{DIM}LLM: {describe_llm()}{RESET}")
    print(
        f"\n{'=' * 74}\n{tr.title} — {len(tr.segments)} đoạn / {len(tr.blocks)} block "
        f"({tr.total_duration_sec // 60} phút)"
        f"\n{DIM}nguồn: {'cuộc họp' if tr.source_type == 'meeting' else 'file MP3'} · "
        f"{'có' if tr.has_speaker else 'không có'} nhãn người nói{RESET}"
        f"\n{'=' * 74}"
    )

    moc = {}

    def da_xong(ten_node: str, _anh: dict) -> None:
        moc[ten_node] = time.perf_counter()
        thu_tu = ["curator", "analyst", "critic", "highlighter"]
        i = thu_tu.index(ten_node) + 1
        truoc = moc.get(thu_tu[i - 2]) if i > 1 else t0
        print(f"  {GREEN}✓{RESET} {i}/4 {ten_node:12} {DIM}{moc[ten_node] - truoc:5.1f}s{RESET}")

    print(f"\n{BOLD}CHẠY PIPELINE{RESET}")
    t0 = time.perf_counter()
    payload = asyncio.run(
        run_meeting_pipeline(tr, trace_dir=args.trace_dir or None, on_step=da_xong)
    )
    elapsed = time.perf_counter() - t0

    if payload.get("pipeline_error"):
        print(f"\n{RED}⚠ PIPELINE DỪNG GIỮA CHỪNG: {payload['pipeline_error']}{RESET}")

    summary = payload.get("summary")
    if summary:
        print(f"\n{BOLD}TỔNG QUAN{RESET}\n  {summary['overview']}")

        crit_by_content = {c["content"]: c for c in payload["critique"]}
        print(f"\n{BOLD}CÁC Ý (đã qua Curator → Analyst → Critic){RESET}")
        for it in summary["items"]:
            c = crit_by_content.get(it["content"])
            mm = ms_to_mmss(by_id[it["evidence"][0]["segment_id"]].start_ms)
            nhan = ""
            if c and c["confidence"] < 1.0:
                nhan = f"  {YELLOW}[tin cậy {c['confidence']:.1f} · {c['verdict']}]{RESET}"
            print(f"  • {it['content']}  {CYAN}[{mm}]{RESET}{nhan}")

    highlights = payload.get("highlights", [])
    if highlights:
        print(f"\n{BOLD}HIGHLIGHT — bản audio rút gọn ({len(highlights)} đoạn){RESET}")
        for h in highlights:
            sao = "★" * h["importance"] + "☆" * (5 - h["importance"])
            print(
                f"  {CYAN}{ms_to_mmss(h['start_ms'])} → {ms_to_mmss(h['end_ms'])}{RESET}"
                f"  {YELLOW}{sao}{RESET}  {h['label']}"
            )

    n_items = len(summary["items"]) if summary else 0
    n_dat = sum(1 for c in payload.get("critique", []) if c["verdict"] == "supported")
    print(
        f"\n{'-' * 74}\n"
        f"{n_items} ý ({GREEN}{n_dat} đạt kiểm chứng{RESET}) · "
        f"{len(highlights)} highlight · {DIM}toàn bộ pipeline: {elapsed:.1f}s{RESET}"
    )

    if args.trace_dir:
        print(f"\n{DIM}Kết quả từng agent: {args.trace_dir}/{{01_curator,02_analyst,03_critic,04_highlighter}}.json{RESET}")
    if args.out:
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Kết quả cuối: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
