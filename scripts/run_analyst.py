"""Chạy thử riêng agent ANALYST — xem tóm tắt và trích dẫn của từng ý.

    # từ đầu ra của Curator (nhanh, không gọi lại Curator)
    python scripts/run_analyst.py data/mock/output_curator.json --json data/mock/output_analyst.json

    # từ file gốc, chạy Curator trước rồi mới Analyst
    python scripts/run_analyst.py data/mock/test.json --curate

Đầu ra giữ NGUYÊN mọi trường của đầu vào (`meeting_id`, `title`, `blocks`, `speaker_*`) và
bổ sung khối `summary` — để Critic đọc một file là có đủ cả claim lẫn transcript gốc đối chiếu.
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
from src.agents.nodes.analyst import Summary, analyze_sync  # noqa: E402
from src.agents.nodes.curator import curate_segments_sync  # noqa: E402
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED, CYAN, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[1m",
)


def show(summary: Summary, segments: list[Segment], canh_bao: list[str]) -> dict:
    by_id = {s.id: s for s in segments}

    print(f"\n{BOLD}TỔNG QUAN{RESET}\n  {summary.overview}")

    if summary.block_topics:
        print(f"\n{BOLD}CHỦ ĐỀ TỪNG BLOCK{RESET}  {DIM}(ngữ cảnh cho Critic){RESET}")
        for bt in summary.block_topics:
            print(f"  {CYAN}{bt.block_id}{RESET}  {bt.topics}")

    chu_de: dict[str, list] = {}
    for it in summary.items:
        chu_de.setdefault(it.topic, []).append(it)

    print(f"\n{BOLD}CÁC Ý CHÍNH{RESET}")
    khop = lech = 0
    for topic, items in chu_de.items():
        print(f"\n  {YELLOW}▸ {topic}{RESET}")
        for it in items:
            moc = ms_to_mmss(by_id[it.evidence[0].segment_id].start_ms)
            print(f"    • {it.content}  {CYAN}[{moc}]{RESET}")
            for e in it.evidence:
                seg = by_id[e.segment_id]
                # quote có nằm trong đoạn gốc không (việc của Critic — ở đây chỉ để quan sát)
                ok = e.quote.strip().lower() in seg.text.lower()
                khop += ok
                lech += not ok
                dau = f"{GREEN}✓{RESET}" if ok else f"{RED}≠{RESET}"
                ai = f" {seg.speaker_label}" if seg.speaker_label else ""
                print(
                    f'      {dau} {DIM}{e.segment_id} | {ms_to_mmss(seg.start_ms)}{ai}{RESET}  "{e.quote}"'
                )
                if not ok:
                    print(f"        {RED}gốc:{RESET} {DIM}{seg.text}{RESET}")

    if canh_bao:
        print(f"\n{RED}CẢNH BÁO{RESET}")
        for c in canh_bao:
            print(f"  ! {c}")

    return {"items": len(summary.items), "ev_khop": khop, "ev_lech": lech}


def main() -> int:
    ap = argparse.ArgumentParser(description="Chạy thử agent Analyst")
    ap.add_argument("file", help="File đầu vào (gốc của Tiến, hoặc đầu ra của Curator)")
    ap.add_argument("--curate", action="store_true", help="Chạy Curator trước khi tóm tắt")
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
    nhan = "có nhãn người nói" if tr.has_speaker else "không có nhãn người nói"
    print(
        f"\n{'=' * 74}\n{tr.title} — {len(segments)} đoạn / {len(tr.blocks)} block"
        f"\n{DIM}nguồn: {nguon} · {nhan} · id={tr.source_id}{RESET}\n{'=' * 74}"
    )

    if args.curate or not any(s.text_cleaned for s in segments):
        print(f"{DIM}  (chạy Curator trước…){RESET}")
        curate_segments_sync(segments, tr.blocks)

    t0 = time.perf_counter()
    summary, canh_bao = analyze_sync(segments, tr.blocks)
    elapsed = time.perf_counter() - t0

    st = show(summary, segments, canh_bao)
    tong_ev = st["ev_khop"] + st["ev_lech"]
    print(
        f"\n{'-' * 74}\n"
        f"{st['items']} ý · {tong_ev} trích dẫn "
        f"({GREEN}{st['ev_khop']} khớp nguyên văn{RESET}, "
        f"{RED if st['ev_lech'] else DIM}{st['ev_lech']} lệch{RESET}) · {elapsed:.1f}s"
    )

    if args.out:
        # Giữ nguyên hình dạng đầu vào + thêm khối `summary`, để Critic đọc một file là đủ
        payload = dump_transcript(tr)
        payload["summary"] = summary.model_dump()
        payload["analyst_warnings"] = canh_bao
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nĐã ghi {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
