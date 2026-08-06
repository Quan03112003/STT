"""Test nhanh voice-to-text (PhoWhisper + khử nhạc/ồn + chấm câu).

Usage (chạy từ thư mục gốc dự án):
    python scripts/test_stt.py
    python scripts/test_stt.py data/test.mp3
    python scripts/test_stt.py data/test.mp3 --fast
    python scripts/test_stt.py data/test.mp3 --no-punct
"""

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

# Xóa cache settings nếu đã load trước khi có .env
from src.config import get_settings

get_settings.cache_clear()

from src.services.punctuation import can_punctuate, punctuate_transcript  # noqa: E402
from src.services.transcription import (  # noqa: E402
    get_whisper_model,
    release_whisper_model,
    transcribe_audio,
)

get_whisper_model.cache_clear()

DEFAULTS = [
    ROOT / "data" / "test.mp3",
    ROOT / "data" / "test2.mp3",
]

WRAP_WIDTH = 80


def wrap_text(text: str, width: int = WRAP_WIDTH) -> str:
    """Xuống dòng ~80 ký tự (giữ nguyên các xuống dòng có sẵn của LLM)."""
    lines: list[str] = []
    for paragraph in text.splitlines():
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            if len(current) + 1 + len(word) <= width:
                current += " " + word
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return "\n".join(lines)


def apply_fast_profile() -> None:
    """Ép profile nhanh: small + beam 1 + denoise off (trừ khi user tự truyền --denoise)."""
    os.environ["WHISPER_MODEL_SIZE"] = "diepho/PhoWhisper-small-ct2"
    os.environ["WHISPER_BEAM_SIZE"] = "1"
    get_settings.cache_clear()
    get_whisper_model.cache_clear()


def main() -> None:
    parser = argparse.ArgumentParser(description="Test voice-to-text (Whisper/PhoWhisper)")
    parser.add_argument(
        "audio",
        nargs="?",
        default=None,
        help="Đường dẫn file audio. Bỏ trống = dùng file mẫu trong data/",
    )
    parser.add_argument(
        "--denoise",
        default=None,
        choices=["auto", "on", "off"],
        help="Ép chế độ khử ồn/nhạc nền (mặc định theo .env / auto)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Đường dẫn file .txt output. Mặc định: cùng tên audio, đuôi .txt",
    )
    parser.add_argument(
        "--no-punct",
        action="store_true",
        help="Bỏ bước LLM thêm dấu câu (không cần API key)",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Profile nhanh: PhoWhisper-small + beam 1 + denoise off (nếu không truyền --denoise)",
    )
    parser.add_argument(
        "--context",
        default="",
        help='Gợi ý ngữ cảnh cho LLM, vd: "cuộc họp marketing", "bản tin thời sự"',
    )
    args = parser.parse_args()

    if args.fast:
        apply_fast_profile()
        if args.denoise is None:
            args.denoise = "off"

    if args.audio:
        paths = [Path(args.audio)]
    else:
        paths = [p for p in DEFAULTS if p.exists()]
        if not paths:
            print("Không tìm thấy file audio mẫu trong data/.")
            print("Cách dùng: python scripts/test_stt.py path/to/audio.mp3")
            sys.exit(1)

    settings = get_settings()
    print(f"Model   : {settings.whisper_model_size}")
    print(f"Device  : {settings.whisper_device} / {settings.whisper_compute_type}")
    print(f"Beam    : {settings.whisper_beam_size}")
    print(f"Denoise : {args.denoise or settings.whisper_denoise}")

    for path in paths:
        if not path.exists():
            print(f"Không tìm thấy: {path}")
            sys.exit(1)

        out_path = Path(args.out) if args.out else path.with_suffix(".txt")

        print("=" * 60)
        print(f"File     : {path}")
        print("Đang transcribe... (lần đầu tải model có thể mất vài phút)")
        t0 = time.perf_counter()
        result = transcribe_audio(str(path), denoise=args.denoise)
        t_stt = time.perf_counter() - t0
        print(f"Language : {result.language}")
        print(f"Duration : {result.duration:.1f}s")
        print(f"Denoised : {result.denoised}")
        print(f"STT time : {t_stt:.1f}s ({result.duration / t_stt:.1f}x realtime)")

        raw_text = result.text
        text = raw_text
        punctuated = False
        t_llm = 0.0
        if not args.no_punct and can_punctuate():
            if settings.llm_provider == "local":
                # GPU 4GB không chứa nổi cả Whisper lẫn Qwen → nhả Whisper trước
                release_whisper_model()
            print(f"Đang thêm dấu câu bằng LLM ({settings.llm_provider}/{settings.model_name})...")
            try:
                t1 = time.perf_counter()
                text = asyncio.run(punctuate_transcript(text, context_hint=args.context))
                t_llm = time.perf_counter() - t1
                punctuated = True
                print(f"LLM time : {t_llm:.1f}s")
            except Exception as e:
                print(f"LLM lỗi, giữ transcript thô: {e}")
        elif not args.no_punct:
            print("(Bỏ qua chấm câu: chưa cấu hình LLM local/API)")

        total = t_stt + t_llm
        print(f"Total    : {total:.1f}s")
        print("-" * 60)
        print(text)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        sections = [
            f"file: {path}",
            f"language: {result.language}",
            f"duration_s: {result.duration:.1f}",
            f"denoised: {result.denoised}",
            f"punctuated: {punctuated}",
            f"whisper: {settings.whisper_model_size}",
            f"beam: {settings.whisper_beam_size}",
            f"stt_s: {t_stt:.1f}",
            f"llm_s: {t_llm:.1f}",
            f"llm: {settings.llm_provider}/{settings.model_name}",
            "",
            "=== RAW (Whisper) ===",
            wrap_text(raw_text),
            "",
        ]
        if punctuated:
            sections.extend(["=== SAU LLM (dấu câu) ===", wrap_text(text), ""])
        out_path.write_text("\n".join(sections), encoding="utf-8")
        print(f"\nĐã ghi: {out_path}")
        print()


if __name__ == "__main__":
    main()
