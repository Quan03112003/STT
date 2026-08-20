"""Convert a Modal PhoWhisper prediction into the canonical agent transcript schema."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prediction", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prediction = json.loads(args.prediction.read_text(encoding="utf-8"))
    grouped: dict[int, list[dict]] = {}
    for index, turn in enumerate(prediction.get("turns", [])):
        start_ms = round(float(turn["start"]) * 1000)
        end_ms = start_ms + round(float(turn["duration"]) * 1000)
        block_index = start_ms // 450_000
        grouped.setdefault(block_index, []).append(
            {
                "id": f"S{index}",
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text_raw": str(turn.get("text", "")).strip(),
                "text_cleaned": "",
                "speaker_label": turn.get("speaker"),
                "confidence": turn.get("confidence"),
            }
        )
    blocks = []
    for block_index, segments in sorted(grouped.items()):
        blocks.append(
            {
                "block_id": f"B{block_index + 1}",
                "header": f"Phần {block_index + 1}",
                "start_ms": segments[0]["start_ms"],
                "end_ms": segments[-1]["end_ms"],
                "segments": segments,
            }
        )
    payload = {
        "job_id": args.prediction.stem.replace(".phowhisper", ""),
        "title": args.prediction.stem,
        "total_duration_sec": round(float(prediction.get("audio_duration_s", 0))),
        "blocks": blocks,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
