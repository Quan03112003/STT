"""Stage B: transcribe only Public Curator samples selected by Stage A."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_INPUT = REPO_ROOT / "Finetune/curator_finetune/data/public_v1/manifests/selected_samples.jsonl"
DEFAULT_OUTPUT = REPO_ROOT / "Finetune/curator_finetune/data/public_v1/phowhisper_output/public_pairs.jsonl"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _atomic_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    temporary.replace(path)


def run(args: argparse.Namespace) -> int:
    selected = _read_jsonl(args.input)
    if len({row["sample_id"] for row in selected}) != len(selected):
        raise RuntimeError("selected manifest contains duplicate sample IDs")
    existing = (
        {row["sample_id"]: row for row in _read_jsonl(args.output)} if args.resume and args.output.is_file() else {}
    )
    pending = [
        row
        for row in selected
        if not (args.resume and existing.get(row["sample_id"], {}).get("phowhisper_status") == "success")
    ]
    limited: list[dict[str, Any]] = []
    audio_limit = args.max_audio_hours * 3600 if args.max_audio_hours is not None else None
    duration = 0.0
    for row in pending:
        candidate_duration = float(row["duration_seconds"])
        if args.max_samples is not None and len(limited) >= args.max_samples:
            break
        if audio_limit is not None and limited and duration + candidate_duration > audio_limit:
            break
        limited.append(row)
        duration += candidate_duration

    print("Public Curator PhoWhisper plan")
    print(f"Samples selected : {len(selected)}")
    print(f"Samples to run   : {len(limited)}")
    print(f"Audio to run     : {duration / 60:.2f} minutes")
    if args.dry_run:
        print("Dry run only; Modal/PhoWhisper was not called.")
        return 0
    if not limited:
        return 0

    # Importing this production entry point is intentional: it preserves the current
    # model routing, beam size, VAD, prompts/hotwords, recovery, and text normalization.
    from src.config import get_settings
    from src.services.stt_modal import transcribe_file_modal

    settings = get_settings()

    started = time.perf_counter()
    success = 0
    failed = 0
    results = dict(existing)
    for index, sample in enumerate(limited, 1):
        sample_id = sample["sample_id"]
        audio_path = REPO_ROOT / sample["audio_path"]
        base = {
            "sample_id": sample_id,
            "source": sample["source"],
            "audio_path": sample["audio_path"],
            "duration_seconds": sample["duration_seconds"],
            "text_reference": sample["reference_original"],
            "reference_normalized_for_eval": sample["reference_normalized_for_eval"],
            "speaker_id": sample.get("speaker_id"),
            "source_split": sample.get("source_split"),
            "license": sample.get("license"),
            "source_key": sample.get("source_key"),
            "source_metadata": sample.get("source_metadata", {}),
        }
        try:
            words, _production_cleaned_text, measured_duration, metrics = transcribe_file_modal(audio_path)
            # `transcribe_file_modal` also returns deterministic production cleanup.
            # Curator input must instead preserve the direct PhoWhisper token text.
            text_raw = " ".join(word.text.strip() for word in words if word.text.strip()).strip()
            if not text_raw:
                raise RuntimeError("PhoWhisper returned no raw words")
            base.update(
                text_raw=text_raw,
                phowhisper_status="success",
                phowhisper_audio_duration_seconds=measured_duration,
                phowhisper_model=metrics.get("model"),
                phowhisper_language=metrics.get("language"),
                phowhisper_config={
                    "backend": "modal",
                    "model": metrics.get("model") or settings.whisper_model_size,
                    "beam_size": settings.whisper_beam_size,
                    "language": metrics.get("language"),
                    "raw_text_source": "modal_transcribe_stream.words",
                    "postprocess_applied_to_text_raw": False,
                },
            )
            success += 1
        except Exception as exc:
            base.update(phowhisper_status="failed", phowhisper_error=f"{type(exc).__name__}: {exc}")
            failed += 1
        results[sample_id] = base
        ordered = [results[row["sample_id"]] for row in selected if row["sample_id"] in results]
        _atomic_jsonl(args.output, ordered)
        print(f"[{index}/{len(limited)}] {sample_id}: {base['phowhisper_status']}")

    elapsed = time.perf_counter() - started
    rtf = elapsed / duration if duration else 0.0
    print("\nPhoWhisper smoke summary")
    print(f"Audio duration : {duration / 60:.2f} minutes")
    print(f"Wall clock     : {elapsed / 60:.2f} minutes")
    print(f"RTF            : {rtf:.3f}")
    print(f"Success        : {success}")
    print(f"Failed         : {failed}")
    print(f"Estimated 9h GPU/client time: {9 * rtf:.2f} hours")
    return 0 if failed == 0 else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-audio-hours", type=float)
    parser.add_argument("--max-samples", type=int)
    args = parser.parse_args()
    if args.max_audio_hours is not None and args.max_audio_hours <= 0:
        parser.error("--max-audio-hours must be positive")
    if args.max_samples is not None and args.max_samples <= 0:
        parser.error("--max-samples must be positive")
    return args


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
