"""Chạy LoRA trên 3 file test, lưu FULL nội dung (không chỉ đếm nhãn) kèm chunk gốc để đọc
tay — kiểm tra chất lượng ngữ nghĩa, không chỉ khớp nhãn.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.chia_noi_dung_qwen import chia_chunk, _hoi_thoai, _mm_ss  # noqa: E402
from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402


def main() -> None:
    import modal

    split = json.loads(Path("D:/provin/train_data/split.json").read_text(encoding="utf-8"))
    test_dir = Path("D:/provin/test")
    ds_dir = Path("D:/provin/ketqua-ds")
    cls = modal.Cls.from_name("p034-qwen-train", "QwenChiaLora")
    obj = cls()

    ket_qua = {}
    for ten_file in split["test_files"]:
        tr_path = next(
            f for f in test_dir.glob("*.md")
            if f.stem.replace(" ", "_").replace("(", "_").replace(")", "_") == ten_file
        )
        tr = doc_transcript(tr_path)
        chunks = chia_chunk(tr.segments)
        hoi_thoai = [_hoi_thoai(c) for c in chunks]

        print(f"=== {ten_file}: chạy LoRA trên {len(chunks)} chunk ===", flush=True)
        ket = obj.chia.remote(hoi_thoai, dung_adapter=True)

        giao_vien = json.loads((ds_dir / f"{ten_file}.json").read_text(encoding="utf-8"))["y"]

        ket_qua[ten_file] = {
            "chunks": [
                {
                    "so": i + 1,
                    "thoi_diem": f"{_mm_ss(chunks[i][0].start_ms)}-{_mm_ss(chunks[i][-1].end_ms)}",
                    "hoi_thoai_goc": hoi_thoai[i],
                    "lora_y": nhom,
                }
                for i, nhom in enumerate(ket)
            ],
            "giao_vien_y": giao_vien,
        }

    out = Path("D:/provin/lora-full-output.json")
    out.write_text(json.dumps(ket_qua, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n-> {out}")


if __name__ == "__main__":
    main()
