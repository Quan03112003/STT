"""Chạy thử riêng agent ANALYST — xem tóm tắt và trích dẫn của từng ý.

    # từ đầu ra của Curator (nhanh, không gọi lại Curator)
    python scripts/run_analyst.py data/mock/output_curator_v5.json

    # từ file mock gốc (chạy Curator trước rồi mới Analyst)
    python scripts/run_analyst.py data/mock/hop_sprint_mien_bac.json --curate

Kiểm chứng đúng một thứ: MỌI ý có chỉ được ra nguồn không, và nguồn đó có thật không.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.formatting import Segment, load_tien_output, ms_to_mmss  # noqa: E402
from src.agents.nodes.analyst import Summary, analyze_sync  # noqa: E402
from src.agents.nodes.curator import curate_segments_sync  # noqa: E402
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED, CYAN, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[1m",
)


def load_segments(path: Path, curate: bool) -> dict[str, list[Segment]]:
    """Nạp từ file mock của Tiến, hoặc từ file đầu ra của Curator."""
    raw = json.loads(path.read_text(encoding="utf-8"))

    # đầu ra Curator: {"tên file": [{id, start_ms, end_ms, text_raw, text_cleaned}, ...]}
    if isinstance(raw, dict) and raw and isinstance(next(iter(raw.values())), list):
        first = next(iter(raw.values()))[0]
        if "text_cleaned" in first:
            return {
                name: [
                    Segment(
                        id=s["id"],
                        start_ms=s["start_ms"],
                        end_ms=s["end_ms"],
                        text_raw=s["text_raw"],
                        text_cleaned=s["text_cleaned"],
                    )
                    for s in items
                ]
                for name, items in raw.items()
            }

    segs = load_tien_output(path)
    if curate:
        print(f"{DIM}  (chạy Curator trước…){RESET}")
        curate_segments_sync(segs)
    else:
        for s in segs:
            s.text_cleaned = s.text_raw
    return {path.name: segs}


def show(summary: Summary, segments: list[Segment], canh_bao: list[str]) -> dict:
    by_id = {s.id: s for s in segments}

    print(f"\n{BOLD}TỔNG QUAN{RESET}\n  {summary.overview}")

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
                print(f'      {dau} {DIM}{e.segment_id} | {ms_to_mmss(seg.start_ms)}{RESET}  "{e.quote}"')
                if not ok:
                    print(f"        {RED}gốc:{RESET} {DIM}{seg.text}{RESET}")

    if canh_bao:
        print(f"\n{RED}CẢNH BÁO{RESET}")
        for c in canh_bao:
            print(f"  ! {c}")

    return {"items": len(summary.items), "ev_khop": khop, "ev_lech": lech}


def main() -> int:
    ap = argparse.ArgumentParser(description="Chạy thử agent Analyst")
    ap.add_argument("file", help="File mock của Tiến, hoặc đầu ra JSON của Curator")
    ap.add_argument("--curate", action="store_true", help="Chạy Curator trước (khi đầu vào là file mock)")
    ap.add_argument("--json", dest="out", help="Ghi kết quả ra file JSON")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR, format="  ! %(message)s")

    if not supports_structured_output():
        print(f"{YELLOW}Provider ({describe_llm()}) không hỗ trợ structured output.{RESET}")
        return 1
    print(f"{DIM}LLM: {describe_llm()}{RESET}")

    nhom = load_segments(Path(args.file), args.curate)
    ket_qua = {}

    for ten, segments in nhom.items():
        print(f"\n{'=' * 74}\n{ten} — {len(segments)} đoạn\n{'=' * 74}")
        t0 = time.perf_counter()
        summary, canh_bao = analyze_sync(segments)
        elapsed = time.perf_counter() - t0

        st = show(summary, segments, canh_bao)
        tong_ev = st["ev_khop"] + st["ev_lech"]
        print(
            f"\n{'-' * 74}\n"
            f"{st['items']} ý · {tong_ev} trích dẫn "
            f"({GREEN}{st['ev_khop']} khớp nguyên văn{RESET}, "
            f"{RED if st['ev_lech'] else DIM}{st['ev_lech']} lệch{RESET}) · {elapsed:.1f}s"
        )
        ket_qua[ten] = {"summary": summary.model_dump(), "canh_bao": canh_bao}

    if args.out:
        Path(args.out).write_text(json.dumps(ket_qua, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nĐã ghi {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
