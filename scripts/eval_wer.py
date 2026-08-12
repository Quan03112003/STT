"""Đo WER của pipeline STT trên dataset ViMD (giọng vùng miền, 63 tỉnh).

Lấy mẫu test qua datasets-server API (chỉ tải đúng số audio cần, không tải cả dataset).

Usage (chạy từ thư mục gốc dự án):
    python scripts/eval_wer.py --region Central --n 8
    python scripts/eval_wer.py --region South --n 8 --denoise off
"""

import argparse
import json
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

import jiwer

sys.path.insert(0, str(Path(__file__).parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from src.services.transcription import transcribe_audio  # noqa: E402

ROWS_API = "https://datasets-server.huggingface.co/rows"
DATASET = "nguyendv02/ViMD_Dataset"
TEST_SPLIT_SIZE = 1550
PAGE_SIZE = 10

# Chuẩn hóa trước khi so WER: bỏ dấu câu, chữ thường (PhoWhisper không trả dấu câu chuẩn)
normalize = jiwer.Compose(
    [
        jiwer.ToLowerCase(),
        jiwer.RemovePunctuation(),
        jiwer.RemoveMultipleSpaces(),
        jiwer.Strip(),
    ]
)


def fetch_rows(region: str, n: int, start_offset: int) -> list[dict]:
    """Quét split test theo trang và lọc theo region.

    API /filter của datasets-server bị lỗi 500 với dataset này (audio quá nặng),
    nên phải quét bằng /rows. Trang nào vượt scan limit của server thì bỏ qua.
    """
    rows: list[dict] = []
    offset = start_offset
    while len(rows) < n and offset < TEST_SPLIT_SIZE:
        url = (
            f"{ROWS_API}?dataset={urllib.parse.quote(DATASET, safe='')}"
            f"&config=default&split=test&offset={offset}&length={PAGE_SIZE}"
        )
        try:
            with urllib.request.urlopen(url) as resp:
                page = json.load(resp)["rows"]
        except urllib.error.HTTPError:
            offset += PAGE_SIZE
            continue
        for item in page:
            if item["row"]["region"] == region and len(rows) < n:
                rows.append(item)
        offset += PAGE_SIZE
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Đo WER trên ViMD")
    parser.add_argument("--region", default="Central", choices=["North", "Central", "South"])
    parser.add_argument("--n", type=int, default=8, help="Số mẫu test")
    parser.add_argument("--offset", type=int, default=700, help="Vị trí bắt đầu quét trong split test")
    parser.add_argument("--denoise", default="auto", choices=["auto", "on", "off"])
    args = parser.parse_args()

    print(f"Tải {args.n} mẫu region={args.region} từ ViMD (quét từ offset {args.offset})...")
    rows = fetch_rows(args.region, args.n, args.offset)

    references, hypotheses = [], []
    for i, item in enumerate(rows, 1):
        row = item["row"]
        audio_url = row["audio"][0]["src"]
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            with urllib.request.urlopen(audio_url) as resp:
                f.write(resp.read())
            tmp_path = f.name

        result = transcribe_audio(tmp_path, denoise=args.denoise)
        Path(tmp_path).unlink()

        ref = normalize(row["text"])
        hyp = normalize(result.text)
        references.append(ref)
        hypotheses.append(hyp)

        sample_wer = jiwer.wer(ref, hyp)
        print(f"[{i}/{len(rows)}] {row['province_name']} ({result.duration:.0f}s) WER={sample_wer:.2%}")
        print(f"    REF: {ref[:120]}")
        print(f"    HYP: {hyp[:120]}")

    overall = jiwer.wer(references, hypotheses)
    print(f"\nWER tổng ({args.region}, n={len(rows)}, denoise={args.denoise}): {overall:.2%}")


if __name__ == "__main__":
    main()
