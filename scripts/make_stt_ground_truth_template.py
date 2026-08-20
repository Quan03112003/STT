import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)

    data = json.loads(input_path.read_text(encoding="utf-8"))

    segments = []

    for block in data.get("blocks", []):
        for seg in block.get("segments", []):
            segments.append(
                {
                    "id": seg["id"],
                    "start_ms": seg["start_ms"],
                    "end_ms": seg["end_ms"],

                    # Giữ lại để người review dễ đối chiếu
                    "text_raw": seg.get("text_raw", ""),
                    "text_cleaned": seg.get("text_cleaned", ""),

                    # CHỈ sửa trường này
                    "human_reference": ""
                }
            )

    output = {
        "job_id": data.get("job_id"),
        "title": data.get("title"),
        "segments": segments,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)

    output_path.write_text(
        json.dumps(
            output,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    print(f"Created: {output_path}")
    print(f"Segments: {len(segments)}")


if __name__ == "__main__":
    main()