"""Test realtime STT 1 mic.

Usage:
    python scripts/live_stt.py
    python scripts/live_stt.py --pick --save
    python scripts/live_stt.py --use-default --save
    python scripts/live_stt.py --list-devices
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from src.config import get_settings  # noqa: E402

get_settings.cache_clear()

from src.services.live_stt import (  # noqa: E402
    format_mic_list,
    get_default_input_id,
    list_input_devices,
    live_transcribe,
    test_mic_level,
)
from src.services.transcription import get_whisper_model, write_segments_json  # noqa: E402

get_whisper_model.cache_clear()
ENV_PATH = ROOT / ".env"


def pick_device_interactive(*, all_devices: bool = False) -> int | None:
    """Chọn mic — Enter = mic Discord/Windows mặc định."""
    devices = list_input_devices(all_devices=all_devices)
    if not devices:
        print("Không tìm thấy mic nào.")
        return None

    default_id = get_default_input_id()
    print("Chọn mic đầu vào (cùng mic Discord nếu Discord đang để Default):")
    print(format_mic_list(devices))
    print()
    if default_id is not None:
        print(f"  Enter = dùng mic mặc định Windows/Discord (ID {default_id})")
    else:
        print("  Enter = mic mặc định hệ thống")
    print("  (thêm --all nếu không thấy mic của bạn)")

    raw = input("Nhập ID mic: ").strip()
    if not raw:
        return default_id
    try:
        device_id = int(raw)
    except ValueError:
        print("ID không hợp lệ.")
        sys.exit(1)

    ids = {m.id for m in devices}
    if device_id not in ids:
        # Cho phép ID có trong full list
        all_ids = {m.id for m in list_input_devices(all_devices=True)}
        if device_id not in all_ids:
            print(f"ID {device_id} không có trong danh sách.")
            sys.exit(1)
    return device_id


def save_mic_to_env(device_id: int | None) -> None:
    """Ghi MIC_DEVICE_ID vào .env để lần sau khỏi chọn lại."""
    value = "" if device_id is None else str(device_id)
    if ENV_PATH.exists():
        text = ENV_PATH.read_text(encoding="utf-8")
        if re.search(r"(?m)^MIC_DEVICE_ID=", text):
            text = re.sub(r"(?m)^MIC_DEVICE_ID=.*$", f"MIC_DEVICE_ID={value}", text)
        else:
            text = (
                text.rstrip()
                + f"\n\n# Mic live STT (= Discord Default nếu để trống)\nMIC_DEVICE_ID={value}\n"
            )
        ENV_PATH.write_text(text, encoding="utf-8")
    else:
        ENV_PATH.write_text(f"MIC_DEVICE_ID={value}\n", encoding="utf-8")

    if device_id is None:
        print("Đã lưu MIC_DEVICE_ID= (mic mặc định Windows/Discord)")
    else:
        print(f"Đã lưu MIC_DEVICE_ID={device_id} vào .env")


def resolve_device_name(device_id: int | None) -> str:
    if device_id is None:
        default_id = get_default_input_id()
        if default_id is None:
            return "mặc định Windows"
        devices = list_input_devices(all_devices=True)
        for m in devices:
            if m.id == default_id:
                return f"{m.name} (DEFAULT/{default_id})"
        return f"mặc định Windows ({default_id})"
    for m in list_input_devices(all_devices=True):
        if m.id == device_id:
            tag = " DEFAULT" if m.is_default else ""
            return f"{m.name} [{m.hostapi}]{tag}"
    return str(device_id)


def main() -> None:
    parser = argparse.ArgumentParser(description="Realtime STT 1 microphone")
    parser.add_argument("--seconds", type=float, default=None, help="Thời lượng ghi (mặc định: đến Ctrl+C)")
    parser.add_argument("--chunk", type=float, default=3.0, help="Độ dài mỗi chunk STT (giây)")
    parser.add_argument("--device", type=int, default=None, help="ID mic (xem --list-devices)")
    parser.add_argument(
        "--use-default",
        action="store_true",
        help="Dùng mic mặc định Windows (= Discord Default)",
    )
    parser.add_argument("--pick", action="store_true", help="Chọn mic tương tác")
    parser.add_argument("--save", action="store_true", help="Lưu mic đã chọn vào .env")
    parser.add_argument("--list-devices", action="store_true", help="Liệt kê mic rồi thoát")
    parser.add_argument("--all", action="store_true", help="Hiện cả thiết bị ảo (Stereo Mix...)")
    parser.add_argument(
        "--test-mic",
        action="store_true",
        help="Chỉ test mic 3s (nói alo) — không chạy Whisper",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Ghi transcript .json (mặc định: data/live_stt.json)",
    )
    args = parser.parse_args()

    if args.list_devices:
        devices = list_input_devices(all_devices=args.all)
        default_id = get_default_input_id()
        print("Mic đầu vào (dòng có DEFAULT = Discord đang dùng nếu Discord để Default):\n")
        print(format_mic_list(devices))
        print()
        if default_id is not None:
            print(f"→ Mic chuẩn Discord/Windows: ID {default_id}")
        print("\nChọn nhanh:")
        print("  python scripts/live_stt.py --use-default --save")
        print("  python scripts/live_stt.py --use-default --test-mic")
        print("  python scripts/live_stt.py --pick --save")
        print("  python scripts/live_stt.py --device <ID> --save")
        return

    device = args.device
    if args.use_default:
        device = get_default_input_id()
        if args.save:
            save_mic_to_env(device)
            get_settings.cache_clear()
    elif args.pick:
        device = pick_device_interactive(all_devices=args.all)
        if args.save:
            save_mic_to_env(device)
            get_settings.cache_clear()
    elif device is None:
        device = get_settings().mic_device_id

    if args.save and args.device is not None:
        save_mic_to_env(args.device)

    print(f"Mic: {resolve_device_name(device)}")

    if args.test_mic:
        test_mic_level(device=device, seconds=3.0)
        return

    settings = get_settings()
    print(f"Model : {settings.whisper_model_size}")
    print(f"GPU   : {settings.whisper_device} / beam<=2 (live)")
    print("Đang load Whisper...")
    get_whisper_model()

    result = live_transcribe(
        chunk_seconds=args.chunk,
        max_seconds=args.seconds,
        device=device,
    )

    out = Path(args.out) if args.out else ROOT / "data" / "live_stt.json"
    if out.suffix.lower() != ".json":
        out = out.with_suffix(".json")
    write_segments_json(out, result.segments)

    print("\n" + "=" * 60)
    print("SEGMENTS JSON")
    print("=" * 60)
    import json

    print(json.dumps(result.segments_json()[:5], ensure_ascii=False, indent=2))
    if len(result.segments) > 5:
        print(f"... (+{len(result.segments) - 5} segments)")
    print(f"\nĐã ghi: {out}")
    print(f"Full text: {result.text or '(trống)'}")


if __name__ == "__main__":
    main()
