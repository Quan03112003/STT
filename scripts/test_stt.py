"""Test voice-to-text (PhoWhisper) — chỉ Whisper, không LLM.

Đầu ra chuẩn: JSON mảng [{text, start, duration}, ...]

Usage:
    python scripts/test_stt.py
    python scripts/test_stt.py data/test.mp3
    python scripts/test_stt.py data/test.mp3 --fast
"""

import argparse
import json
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

from src.config import get_settings

get_settings.cache_clear()

from src.services.transcription import (  # noqa: E402
    get_whisper_model,
    transcribe_audio,
    write_segments_json,
)

get_whisper_model.cache_clear()

DEFAULTS = [
    ROOT / "data" / "test.mp3",
    ROOT / "data" / "test2.mp3",
]


def apply_fast_profile() -> None:
    os.environ["WHISPER_MODEL_SIZE"] = "diepho/PhoWhisper-small-ct2"
    os.environ["WHISPER_BEAM_SIZE"] = "1"
    get_settings.cache_clear()
    get_whisper_model.cache_clear()


def main() -> None:
    parser = argparse.ArgumentParser(description="Test voice-to-text (Whisper only, no LLM)")
    parser.add_argument("audio", nargs="?", default=None, help="File audio (mp3/wav/...)")
    parser.add_argument("--denoise", default=None, choices=["auto", "on", "off"])
    parser.add_argument("--out", default=None, help="Output .json (mặc định: cùng tên audio)")
    parser.add_argument(
        "--fast",
        action="store_true",
        help="PhoWhisper-small + beam 1 + denoise off",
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

        out_path = Path(args.out) if args.out else path.with_suffix(".json")
        if out_path.suffix.lower() != ".json":
            out_path = out_path.with_suffix(".json")

        print("=" * 60)
        print(f"File     : {path}")
        print("Đang transcribe (Whisper only)...")
        t0 = time.perf_counter()
        result = transcribe_audio(str(path), denoise=args.denoise)
        t_stt = time.perf_counter() - t0
        print(f"Language : {result.language}")
        print(f"Duration : {result.duration:.1f}s")
        print(f"Denoised : {result.denoised}")
        print(f"Segments : {len(result.segments)}")
        print(f"STT time : {t_stt:.1f}s ({result.duration / max(t_stt, 1e-6):.1f}x realtime)")

        payload = result.segments_json()
        write_segments_json(out_path, payload)

        meta_path = out_path.with_suffix(".meta.json")
        meta_path.write_text(
            json.dumps(
                {
                    "file": str(path),
                    "language": result.language,
                    "duration_s": round(result.duration, 1),
                    "denoised": result.denoised,
                    "whisper": settings.whisper_model_size,
                    "beam": settings.whisper_beam_size,
                    "stt_s": round(t_stt, 1),
                    "full_text": result.text,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        print("-" * 60)
        preview = json.dumps(payload[:3], ensure_ascii=False, indent=2)
        print(preview)
        if len(payload) > 3:
            print(f"... (+{len(payload) - 3} segments)")
        print(f"\nĐã ghi: {out_path}")
        print(f"Meta  : {meta_path}")
        print()


if __name__ == "__main__":
    main()
