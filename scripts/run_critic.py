"""Chạy thử riêng agent CRITIC — kiểm chứng bản tóm tắt của Analyst.

    python scripts/run_critic.py data/mock/output_analyst.json --json data/mock/output_critic.json

Đầu vào là file đầu ra của Analyst (đã có cả transcript lẫn `summary`).
Đầu ra giữ nguyên mọi trường + thêm khối `critique`, và cập nhật `confidence` cho từng ý.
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
from src.agents.nodes.critic import ItemCritique, critique_sync  # noqa: E402
from src.services.llm import describe_llm, supports_structured_output  # noqa: E402

DIM, RESET, GREEN, YELLOW, RED, CYAN, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[1m",
)
BIEU_TUONG = {
    "supported": (GREEN, "✓ ĐẠT"),
    "partial": (YELLOW, "◐ MỘT PHẦN"),
    "unsupported": (RED, "✗ KHÔNG CÓ CƠ SỞ"),
    "drop": (RED, "✗ LOẠI"),
}


def show(critiques: list[ItemCritique], summary: Summary, segments) -> dict:
    by_id = {s.id: s for s in segments}
    dem = {"supported": 0, "partial": 0, "unsupported": 0, "drop": 0}
    con_lai = {id(it): it for it in summary.items}

    print(f"\n{BOLD}KẾT QUẢ KIỂM CHỨNG{RESET}")
    for c in critiques:
        dem[c.verdict] = dem.get(c.verdict, 0) + 1
        mau, nhan = BIEU_TUONG[c.verdict]
        print(f"\n  {mau}{nhan}{RESET}  {DIM}(tin cậy {c.confidence:.1f}){RESET}")
        print(f"    {c.content}")
        print(f"    {DIM}→ {c.reason}{RESET}")
        for b in c.evidence_bo:
            print(f"    {RED}✗ loại bằng chứng{RESET} {DIM}{b}{RESET}")
        if c.curator_nghi_ngo:
            print(f"    {YELLOW}⚠ nghi Curator sửa sai — kiểm lại text_thô{RESET}")

    print(f"\n{BOLD}BẢN TÓM TẮT SAU KIỂM CHỨNG{RESET}")
    for it in summary.items:
        c = next((x for x in critiques if x.content == it.content), None)
        nhan = ""
        if c and c.confidence < 1.0:
            nhan = f"  {YELLOW}[AI suy luận]{RESET}"
        moc = ms_to_mmss(by_id[it.evidence[0].segment_id].start_ms)
        print(f"  • {it.content}  {CYAN}[{moc}]{RESET}{nhan}")

    return dem


def main() -> int:
    ap = argparse.ArgumentParser(description="Chạy thử agent Critic")
    ap.add_argument("file", help="File đầu ra của Analyst")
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
        print(f"{RED}File này chưa có khối `summary` — chạy run_analyst.py trước.{RESET}")
        return 1

    tr = load_transcript(Path(args.file))
    summary = Summary.model_validate(raw["summary"])
    segments = tr.segments

    print(
        f"\n{'=' * 74}\n{tr.title} — {len(summary.items)} ý cần kiểm chứng"
        f"\n{DIM}{len(segments)} đoạn / {len(tr.blocks)} block · cửa sổ lân cận ±2 đoạn{RESET}"
        f"\n{'=' * 74}"
    )

    t0 = time.perf_counter()
    summary, critiques = critique_sync(summary, segments)
    elapsed = time.perf_counter() - t0

    dem = show(critiques, summary, segments)
    print(
        f"\n{'-' * 74}\n"
        f"{GREEN}{dem['supported']} đạt{RESET} · "
        f"{YELLOW}{dem['partial']} một phần{RESET} · "
        f"{RED}{dem['unsupported']} không cơ sở{RESET} · "
        f"{RED}{dem['drop']} bị loại{RESET} · {elapsed:.1f}s"
    )

    if args.out:
        payload = dump_transcript(tr)
        payload["summary"] = summary.model_dump()
        payload["analyst_warnings"] = raw.get("analyst_warnings", [])
        payload["critique"] = [c.model_dump() for c in critiques]
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nĐã ghi {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
