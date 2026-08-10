"""MP3 → diarize + STT (align) → transcript nháp + clip demo thư ký.

Không dùng LLM. Teammate nhận *.transcript.json (sau khi apply map) để làm biên bản.

Usage:
    python scripts/diarize_stt.py data/hop.mp3 --speakers 3
    python scripts/diarize_stt.py data/hop.mp3 --speakers 3 --map data/enroll/hop/speaker_map.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from src.config import get_settings

get_settings.cache_clear()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Diarization + PhoWhisper → transcript (+ enroll clips)"
    )
    parser.add_argument("audio", help="Đường dẫn mp3/wav/...")
    parser.add_argument(
        "--out",
        default=None,
        help="Output turns .diarize.json (mặc định: <audio>.diarize.json)",
    )
    parser.add_argument(
        "--transcript",
        default=None,
        help="Output schema bàn giao (mặc định: <audio>.transcript.json)",
    )
    parser.add_argument(
        "--speakers",
        type=int,
        default=None,
        help="Số người nói nếu biết (ổn định hơn)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Cluster threshold khi không biết số speaker",
    )
    parser.add_argument(
        "--enroll-dir",
        default=None,
        help="Thư mục clip demo (mặc định: data/enroll/<stem>)",
    )
    parser.add_argument(
        "--no-enroll",
        action="store_true",
        help="Không xuất clip demo / speaker_map template",
    )
    parser.add_argument(
        "--map",
        default=None,
        help="speaker_map.json — nếu có, ghi transcript đã gán tên",
    )
    args = parser.parse_args()

    # Chuẩn họp: medium + beam 5 + CUDA (theo .env; fallback nếu thiếu)
    os.environ.setdefault("WHISPER_MODEL_SIZE", "diepho/PhoWhisper-medium-ct2")
    os.environ.setdefault("WHISPER_BEAM_SIZE", "5")
    os.environ.setdefault("WHISPER_DEVICE", "cuda")
    os.environ.setdefault("WHISPER_COMPUTE_TYPE", "int8_float16")
    get_settings.cache_clear()

    from faster_whisper.audio import decode_audio  # noqa: E402

    from src.services.diarization import models_ready  # noqa: E402
    from src.services.diarize_stt import (  # noqa: E402
        diarize_and_transcribe,
        write_turns_json,
    )
    from src.services.enroll_clips import export_enroll_clips  # noqa: E402
    from src.services.transcription import SAMPLE_RATE, get_whisper_model  # noqa: E402
    from src.services.transcript_schema import (  # noqa: E402
        apply_speaker_map,
        draft_from_turns,
        load_speaker_map,
        write_speaker_map_template,
        write_transcript,
    )

    get_whisper_model.cache_clear()

    if not models_ready():
        print("Thiếu model diarization.")
        print(
            "Chạy: powershell -ExecutionPolicy Bypass -File "
            "scripts\\download_diarization_models.ps1"
        )
        sys.exit(1)

    audio = Path(args.audio)
    if not audio.is_file():
        print(f"Không tìm thấy: {audio}")
        sys.exit(1)

    settings = get_settings()
    print(f"Whisper : {settings.whisper_model_size}")
    print(f"Device  : {settings.whisper_device} / beam={settings.whisper_beam_size}")
    print("Mode    : align (STT cả file + gán speaker)")
    print(f"STT VAD : {settings.diarization_stt_vad}")
    print(
        f"Parallel: {settings.diarization_parallel} "
        "(Sherpa CPU ∥ PhoWhisper GPU)"
    )
    print(
        f"Threads : sherpa={settings.diarization_num_threads}  "
        f"whisper_cpu={settings.whisper_cpu_threads}"
    )
    print(f"File    : {audio}")
    print("Đang diarize + STT (không LLM)...")

    result = diarize_and_transcribe(
        str(audio),
        num_speakers=args.speakers,
        cluster_threshold=args.threshold,
    )

    meeting_id = audio.stem
    out_turns = Path(args.out) if args.out else audio.with_suffix(".diarize.json")
    write_turns_json(out_turns, result.turns)

    diar_path = out_turns.with_name(
        out_turns.name.replace(".diarize.json", ".diarization.json")
        if out_turns.name.endswith(".diarize.json")
        else out_turns.stem + ".diarization.json"
    )
    if diar_path == out_turns:
        diar_path = out_turns.with_suffix(".diarization.json")
    diar_path.write_text(
        json.dumps(
            [s.to_dict() for s in result.diarization],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    enroll_dir = (
        Path(args.enroll_dir)
        if args.enroll_dir
        else ROOT / "data" / "enroll" / meeting_id
    )
    enroll_rel = ""
    clips_info: list[dict] = []
    if not args.no_enroll:
        pcm = np.asarray(
            decode_audio(str(audio), sampling_rate=SAMPLE_RATE),
            dtype=np.float32,
        ).reshape(-1)
        clips = export_enroll_clips(pcm, result.diarization, enroll_dir)
        clips_info = [c.to_dict() for c in clips]
        (enroll_dir / "clips.json").write_text(
            json.dumps(clips_info, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        speakers = sorted(
            {t.speaker for t in result.turns}
            | {s.speaker for s in result.diarization}
        )
        map_template = write_speaker_map_template(
            enroll_dir / "speaker_map.json", speakers
        )
        enroll_rel = str(enroll_dir)
        print(f"Enroll clips: {len(clips)} → {enroll_dir}")
        print(f"Map template: {map_template}")

    draft = draft_from_turns(
        result.turns,
        meeting_id=meeting_id,
        audio_file=str(audio),
        duration_s=result.audio_duration_s,
        mode=result.mode,
        enroll_dir=enroll_rel,
    )

    transcript_out = (
        Path(args.transcript)
        if args.transcript
        else audio.with_suffix(".transcript.json")
    )
    if args.map:
        speaker_map = load_speaker_map(args.map)
        draft = apply_speaker_map(draft, speaker_map)
    write_transcript(transcript_out, draft)

    meta = out_turns.with_name(
        out_turns.name.replace(".diarize.json", ".diarize.meta.json")
        if out_turns.name.endswith(".diarize.json")
        else out_turns.stem + ".meta.json"
    )
    meta.write_text(
        json.dumps(
            {
                "file": str(audio),
                "audio_duration_s": round(result.audio_duration_s, 2),
                "diarize_s": round(result.diarize_s, 2),
                "stt_s": round(result.stt_s, 2),
                "wall_s": round(result.wall_s, 2),
                "total_s": round(result.total_s, 2),
                "parallel": result.parallel,
                "realtime_factor": round(
                    result.audio_duration_s / max(result.total_s, 1e-6), 2
                ),
                "pct_of_audio": round(
                    100.0 * result.total_s / max(result.audio_duration_s, 1e-6), 1
                ),
                "num_diar_segments": len(result.diarization),
                "num_turns": len(result.turns),
                "speakers": sorted({t.speaker for t in result.turns}),
                "whisper": settings.whisper_model_size,
                "mode": result.mode,
                "stt_vad": settings.diarization_stt_vad,
                "transcript": str(transcript_out),
                "diarization": str(diar_path),
                "enroll_dir": enroll_rel,
                "enroll_clips": len(clips_info),
                "mapped": bool(args.map),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("-" * 60)
    preview = result.to_json()[:5]
    print(json.dumps(preview, ensure_ascii=False, indent=2))
    if len(result.turns) > 5:
        print(f"... (+{len(result.turns) - 5} turns)")
    seq = result.diarize_s + result.stt_s
    pct = 100.0 * result.total_s / max(result.audio_duration_s, 1e-6)
    print(
        f"\nTiming: diarize={result.diarize_s:.1f}s  stt={result.stt_s:.1f}s  "
        f"wall={result.total_s:.1f}s"
        + (f"  (parallel, seq-sum={seq:.1f}s)" if result.parallel else "")
        + f"  | {pct:.0f}% thời lượng MP3"
        f"  ({result.audio_duration_s / max(result.total_s, 1e-6):.1f}x realtime)"
    )
    print(f"Turns     : {out_turns}")
    print(f"Diarization: {diar_path}")
    print(f"Transcript: {transcript_out}")
    print(f"Meta      : {meta}")
    if args.map:
        print("Đã áp speaker map (transcript có tên).")
    elif not args.no_enroll:
        print(
            "Tiếp: điền tên trong speaker_map.json rồi chạy "
            "scripts/apply_speaker_map.py"
        )


if __name__ == "__main__":
    main()
