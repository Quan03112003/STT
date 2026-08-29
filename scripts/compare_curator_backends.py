"""Chạy MỘT lô transcript thật qua cả DeepSeek lẫn Qwen-Modal rồi in bảng đối chiếu.

    modal profile activate concainit452005
    CURATOR_COMPARE=true CURATOR_DEBUG_FULL_IO=true \
      .venv/bin/python scripts/compare_curator_backends.py

Mặc định lấy dữ liệu HỌP THẬT đã đi qua PhoWhisper (`workshop_final_v1/dev.jsonl` — split
dev, KHÔNG nằm trong tập train của adapter). Truyền `--file` để dùng nguồn khác.

Script này KHÔNG chạy pipeline phía sau: nó chỉ soi đúng bước Curator.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.formatting import Block, Segment  # noqa: E402
from src.agents.nodes.curator import curate_segments_sync  # noqa: E402
from src.config import get_settings  # noqa: E402

MAC_DINH = Path("Finetune/_shared/corpus/workshop_final_v1/dev.jsonl")


def main() -> int:
    ap = argparse.ArgumentParser(description="Đối chiếu Curator DeepSeek vs Qwen")
    ap.add_argument("--file", default=str(MAC_DINH), help="JSONL có input_segments")
    ap.add_argument("--row", type=int, default=None, help="Chỉ số dòng; mặc định lấy dòng nhiều đoạn nhất")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING, format="  ! %(message)s"
    )

    settings = get_settings()
    if not settings.curator_compare:
        print("CURATOR_COMPARE chưa bật — sẽ chỉ chạy 1 backend, không có bảng đối chiếu.")
        print("Chạy lại với: CURATOR_COMPARE=true ...")

    rows = [json.loads(x) for x in Path(args.file).read_text(encoding="utf-8").splitlines() if x.strip()]
    row = rows[args.row] if args.row is not None else max(rows, key=lambda r: len(r["input_segments"]))

    segs = [
        Segment(
            id=z["id"],
            start_ms=int(z.get("start_ms", i * 5000)),
            end_ms=int(z.get("end_ms", i * 5000 + 4000)),
            text_raw=z["text"],
        )
        for i, z in enumerate(row["input_segments"])
    ]
    blocks = [Block(id="B1", header="", start_ms=segs[0].start_ms, end_ms=segs[-1].end_ms, segments=segs)]

    curate_segments_sync(
        segs,
        blocks,
        nguon={
            "source_type": row.get("source_type"),
            "source_id": row.get("source_id"),
            "job_id": row.get("sample_id"),
        },
    )

    # Bản chuẩn (gold) chỉ để người đọc tự chấm — KHÔNG dùng làm điểm tự động.
    gold = {z["id"]: z["text"] for z in row.get("target_segments", [])}
    if gold:
        print()
        print("[BẢN CHUẨN DO NGƯỜI SOÁT — chỉ để đối chiếu bằng mắt]")
        print()
        for s in segs:
            print(f"[{s.id}] {gold.get(s.id, '(không có)')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
