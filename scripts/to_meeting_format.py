"""Bọc output PHẲNG thật của Tiến (`{text, start, duration}`) thành schema chuẩn có `blocks`,
để đưa thẳng vào `run_pipeline.py`.

    # 1. Tiến chạy STT trên file thật, ra 2 file cạnh nhau:
    #      hop.json        [{"text": "...", "start": 24.5, "duration": 6.44}, ...]
    #      hop.meta.json   {"duration_s": ..., "language": ..., "full_text": ...}
    python scripts/test_stt.py path/to/hop.mp3

    # 2. Bọc thành schema chuẩn (tự đọc hop.meta.json cạnh đó nếu có)
    python scripts/to_meeting_format.py path/to/hop.json --title "Họp nhóm 08/08" \\
        --out data/mock/hop_that.json

    # 3. Chạy pipeline như bình thường
    python scripts/run_pipeline.py data/mock/hop_that.json --json data/mock/output_pipeline.json

Đây là giải pháp TẠM: chia block theo mốc thời gian cố định (`--block-minutes`, mặc định
7.5 phút), KHÔNG phải theo khoảng lặng thật. Khi Tiến bàn giao phần cắt theo khoảng lặng,
bước này bỏ qua — dùng thẳng file Tiến xuất ra (đã có `blocks`) cho `run_pipeline.py`.
Xem docstring `to_meeting_format()` trong `src/agents/formatting.py` để biết chi tiết.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.formatting import to_meeting_format  # noqa: E402

DIM, RESET, GREEN, YELLOW, CYAN, BOLD = (
    "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[36m", "\033[1m",
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Bọc output phẳng của Tiến thành schema chuẩn (có blocks)")
    ap.add_argument("file", help="File JSON phẳng của Tiến: [{text, start, duration}, ...]")
    ap.add_argument("--title", help="Tên cuộc họp/file. Mặc định: tên file + language từ .meta.json")
    ap.add_argument("--job-id", help="Dùng khi đây là file MP3 upload (module 5.1)")
    ap.add_argument("--meeting-id", help="Dùng khi đây là cuộc họp LiveKit (module 5.4)")
    ap.add_argument("--block-minutes", type=float, default=7.5, help="Độ dài block NOMINAL (mặc định 7.5 phút)")
    ap.add_argument("--out", help="File JSON đầu ra. Mặc định: <file>.meeting.json")
    args = ap.parse_args()

    src = Path(args.file)
    if not src.exists():
        print(f"{YELLOW}Không tìm thấy: {src}{RESET}")
        return 1

    items = json.loads(src.read_text(encoding="utf-8"))
    if isinstance(items, dict) and "blocks" in items:
        print(
            f"{YELLOW}File này đã có `blocks` rồi — Tiến chắc đã ship phần cắt khoảng lặng.{RESET}\n"
            f"Dùng thẳng file này cho run_pipeline.py, không cần qua script này nữa."
        )
        return 1

    # .meta.json cạnh file (do test_stt.py/live_stt.py ghi) — lấy duration_s chính xác hơn
    # là suy từ đoạn cuối (file có thể có khoảng lặng dài ở cuối mà STT không bắt được).
    meta_path = src.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    title = args.title or meta.get("file") or src.stem
    total_duration_sec = meta.get("duration_s")

    payload = to_meeting_format(
        items,
        title=title,
        job_id=args.job_id,
        meeting_id=args.meeting_id,
        total_duration_sec=total_duration_sec,
        block_minutes=args.block_minutes,
    )

    out_path = Path(args.out) if args.out else src.with_suffix(".meeting.json")
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    khoa = "job_id" if "job_id" in payload else "meeting_id"
    print(f"{DIM}{'=' * 66}{RESET}")
    print(f"{BOLD}{title}{RESET}")
    print(
        f"  {khoa}: {payload[khoa]}\n"
        f"  {len(items)} đoạn → {GREEN}{len(payload['blocks'])} block{RESET} "
        f"(~{args.block_minutes:.1f} phút/block, NOMINAL — chưa theo khoảng lặng thật)\n"
        f"  Tổng: {payload['total_duration_sec'] // 60} phút"
        f"{' (từ .meta.json)' if total_duration_sec else ' (suy từ đoạn cuối — .meta.json không có)'}"
    )
    for b in payload["blocks"]:
        print(f"    {CYAN}{b['block_id']}{RESET}  {b['header']}  {len(b['segments'])} đoạn")
    print(f"{DIM}{'=' * 66}{RESET}")
    print(f"Đã ghi: {out_path}")
    print(f"\n{DIM}Bước tiếp theo:{RESET} python scripts/run_pipeline.py {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
