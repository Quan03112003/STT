"""Xuất clip demo WAV theo SPEAKER để thư ký nghe và gán nhãn.

Usage:
    python scripts/export_enroll_clips.py data/hop.mp3 --diarization data/hop.diarization.json
    python scripts/export_enroll_clips.py data/hop.mp3 --speakers 3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export enrollment clips per SPEAKER")
    parser.add_argument("audio", help="File mp3/wav")
    parser.add_argument(
        "--diarization",
        default=None,
        help="File .diarization.json (nếu bỏ trống: chạy diarize lại)",
    )
    parser.add_argument("--speakers", type=int, default=None)
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Thư mục clip (mặc định: data/enroll/<stem>)",
    )
    parser.add_argument("--min-s", type=float, default=3.0)
    parser.add_argument("--max-s", type=float, default=8.0)
    parser.add_argument("--per-speaker", type=int, default=1)
    args = parser.parse_args()

    from faster_whisper.audio import decode_audio

    from src.services.diarization import DiarizationSegment, diarize_audio, models_ready
    from src.services.enroll_clips import export_enroll_clips
    from src.services.transcription import SAMPLE_RATE
    from src.services.transcript_schema import write_speaker_map_template

    audio_path = Path(args.audio)
    if not audio_path.is_file():
        print(f"Không tìm thấy: {audio_path}")
        sys.exit(1)

    audio = np.asarray(
        decode_audio(str(audio_path), sampling_rate=SAMPLE_RATE),
        dtype=np.float32,
    ).reshape(-1)

    if args.diarization:
        raw = json.loads(Path(args.diarization).read_text(encoding="utf-8"))
        diar_segs = [
            DiarizationSegment(
                speaker=str(s["speaker"]),
                start=float(s["start"]),
                end=float(s.get("end") or (s["start"] + s.get("duration", 0))),
            )
            for s in raw
        ]
    else:
        if not models_ready():
            print("Thiếu model diarization. Chạy scripts/download_diarization_models.ps1")
            sys.exit(1)
        print("Đang diarize...")
        diar_segs = diarize_audio(audio, SAMPLE_RATE, num_speakers=args.speakers)

    meeting_id = audio_path.stem
    out_dir = Path(args.out_dir) if args.out_dir else ROOT / "data" / "enroll" / meeting_id
    clips = export_enroll_clips(
        audio,
        diar_segs,
        out_dir,
        min_s=args.min_s,
        max_s=args.max_s,
        per_speaker=args.per_speaker,
    )

    manifest = out_dir / "clips.json"
    manifest.write_text(
        json.dumps([c.to_dict() for c in clips], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    speakers = sorted({c.speaker for c in clips} | {s.speaker for s in diar_segs})
    map_path = write_speaker_map_template(out_dir / "speaker_map.json", speakers)

    print(f"Clips: {len(clips)} → {out_dir}")
    for c in clips:
        print(f"  {c.speaker}: {c.path.name} ({c.duration:.1f}s @ {c.start:.1f}s)")
    print(f"Manifest : {manifest}")
    print(f"Map template (điền tên): {map_path}")


if __name__ == "__main__":
    main()
