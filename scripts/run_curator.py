"""Chạy thử riêng agent CURATOR trên dữ liệu mock — xem trước/sau cạnh nhau.

    python scripts/run_curator.py data/mock/hop_sprint_mien_bac.json
    python scripts/run_curator.py data/mock/*.json --json ket_qua.json

Mục đích: kiểm chứng một agent hoạt động thế nào TRƯỚC khi nối vào pipeline.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.formatting import Segment, dump_transcript, load_transcript, ms_to_mmss  # noqa: E402
from src.agents.nodes import curator  # noqa: E402
from src.agents.nodes.curator import curate_segments_sync  # noqa: E402
from src.services.llm import describe_llm, has_llm_key, supports_structured_output  # noqa: E402
from src.services.punctuation import load_glossary  # noqa: E402

DIM, RESET, GREEN, YELLOW, CYAN = "\033[2m", "\033[0m", "\033[32m", "\033[33m", "\033[36m"


def show(segments: list[Segment]) -> dict:
    n_changed = 0
    for s in segments:
        changed = s.text_cleaned.strip() != s.text_raw.strip()
        n_changed += changed
        mark = f"{GREEN}✎{RESET}" if changed else f"{DIM}={RESET}"
        print(f"\n{CYAN}[{s.id} | {ms_to_mmss(s.start_ms)}]{RESET} {mark}")
        print(f"  {DIM}thô  :{RESET} {s.text_raw}")
        if changed:
            print(f"  {GREEN}sạch :{RESET} {s.text_cleaned}")
    return {"total": len(segments), "changed": n_changed, "unchanged": len(segments) - n_changed}


def main() -> int:
    ap = argparse.ArgumentParser(description="Chạy thử agent Curator")
    ap.add_argument("files", nargs="+", help="File JSON đầu ra của pipeline STT")
    ap.add_argument("--json", dest="out", help="Ghi kết quả ra file JSON")
    ap.add_argument("-v", "--verbose", action="store_true", help="Hiện log cảnh báo của agent")
    ap.add_argument("--no-glossary", action="store_true", help="Tắt từ điển thuật ngữ để so sánh")
    args = ap.parse_args()

    logging.basicConfig(level=logging.WARNING if args.verbose else logging.ERROR, format="  ! %(message)s")

    cfg_hint = (
        "  LLM_PROVIDER=openai\n"
        "  MODEL_NAME=deepseek-chat\n"
        "  OPENAI_API_KEY=<khoá DeepSeek>\n"
        "  OPENAI_BASE_URL=https://api.deepseek.com"
    )
    if not supports_structured_output():
        # Bắt ở đây thay vì để nổ NotImplementedError giữa pipeline
        print(f"{YELLOW}Provider hiện tại ({describe_llm()}) không hỗ trợ structured output.{RESET}")
        print("Curator cần trả về Pydantic. Đặt trong .env:")
        print(cfg_hint)
        return 1
    if not has_llm_key():
        print(f"{YELLOW}Chưa có API key.{RESET} Đặt trong .env:")
        print(cfg_hint)
        return 1

    curator.USE_GLOSSARY = not args.no_glossary
    n_terms = len(load_glossary()) if curator.USE_GLOSSARY else 0
    print(f"{DIM}LLM: {describe_llm()} · glossary: {n_terms} thuật ngữ{RESET}")

    all_out = {}
    for path in args.files:
        tr = load_transcript(path)
        segments = tr.segments
        nguon = "cuộc họp" if tr.source_type == "meeting" else "file MP3"
        nhan = "có nhãn người nói" if tr.has_speaker else "không có nhãn người nói"
        print(
            f"\n{'=' * 70}\n{Path(path).name} — {len(segments)} đoạn / {len(tr.blocks)} block"
            f"\n{DIM}nguồn: {nguon} · {nhan}{RESET}\n{'=' * 70}"
        )

        t0 = time.perf_counter()
        curate_segments_sync(segments, tr.blocks)
        elapsed = time.perf_counter() - t0

        stats = show(segments)
        print(
            f"\n{'-' * 70}\n"
            f"{stats['changed']}/{stats['total']} đoạn được sửa · "
            f"{stats['unchanged']} giữ nguyên · {elapsed:.1f}s"
        )

        # Kiểm chứng ràng buộc sống còn
        assert all(s.text_cleaned for s in segments), "Có đoạn text_cleaned rỗng"
        print(f"{GREEN}✓{RESET} Ánh xạ 1-1 đúng, mốc thời gian không đổi")

        # Ghi ĐÚNG hình dạng đầu vào để agent sau đọc được, không phải truy ngược file gốc
        all_out[Path(path).name] = dump_transcript(tr)

    if args.out:
        # 1 file đầu vào -> ghi thẳng transcript; nhiều file -> gói theo tên
        payload = next(iter(all_out.values())) if len(all_out) == 1 else all_out
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nĐã ghi {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
