"""Áp speaker_map.json lên transcript nháp → JSON bàn giao có tên thật.

Usage:
    python scripts/apply_speaker_map.py data/hop.transcript.json --map data/enroll/hop/speaker_map.json
    python scripts/apply_speaker_map.py data/hop.diarize.json --map map.json --out data/hop.transcript.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply speaker name map → meeting transcript JSON"
    )
    parser.add_argument("transcript", help="File .transcript.json hoặc .diarize.json")
    parser.add_argument("--map", required=True, help="speaker_map.json")
    parser.add_argument(
        "--out",
        default=None,
        help="Output (mặc định: <stem>.transcript.json cạnh input)",
    )
    parser.add_argument(
        "--audio-file",
        default=None,
        help="Ghi đè trường audio_file nếu transcript thiếu",
    )
    args = parser.parse_args()

    from src.services.transcript_schema import (
        apply_speaker_map,
        load_speaker_map,
        load_transcript,
        write_transcript,
    )

    src = Path(args.transcript)
    if not src.is_file():
        print(f"Không tìm thấy: {src}")
        sys.exit(1)
    map_path = Path(args.map)
    if not map_path.is_file():
        print(f"Không tìm thấy map: {map_path}")
        sys.exit(1)

    draft = load_transcript(src)
    if args.audio_file:
        draft.audio_file = args.audio_file
    speaker_map = load_speaker_map(map_path)
    labeled = apply_speaker_map(draft, speaker_map)

    out = Path(args.out) if args.out else src.with_suffix(".transcript.json")
    if out.resolve() == src.resolve() and src.suffix == ".transcript.json":
        pass  # overwrite ok
    elif args.out is None and src.name.endswith(".diarize.json"):
        out = src.with_name(src.name.replace(".diarize.json", ".transcript.json"))
    elif args.out is None and not src.name.endswith(".transcript.json"):
        out = src.with_suffix(".transcript.json")

    write_transcript(out, labeled)

    named = sum(1 for s in labeled.speakers.values() if s.name)
    print(f"Speakers mapped: {named}/{len(labeled.speakers)}")
    for sp, info in sorted(labeled.speakers.items()):
        label = info.name or "(chưa gán)"
        role = f" [{info.role}]" if info.role else ""
        print(f"  {sp} → {label}{role}")
    print(f"Turns: {len(labeled.turns)}")
    print(f"Đã ghi: {out}")


if __name__ == "__main__":
    main()
