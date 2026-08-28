"""Kiểm tra adapter Curator Stage-1 dưới local rồi đẩy lên Modal Volume.

Chạy MỘT LẦN trước `modal deploy src/modal/curator_qwen.py`:

    modal profile activate thangg05
    .venv/bin/python scripts/upload_curator_qwen_modal.py

Chốt sha256 ngay trong script (giống `upload_templateparser_v5_modal.py`): adapter là thứ
quyết định hành vi model, nên đẩy nhầm bản khác mà không ai biết là kịch bản tệ nhất —
thà dừng còn hơn deploy một model không rõ nguồn gốc.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Ứng viên Qwen HIỆN TẠI = IT85 checkpoint-22 (adapter fallback bất biến của Curator).
ADAPTER_DIR = ROOT / "Finetune/curator_finetune/runs/fallbacks/curator_stage1_it85_checkpoint22"
VOLUME = "p034-curator-models"
REMOTE_DIR = "/curator_stage1"

EXPECTED = {
    "adapter_model.safetensors": "808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8",
    "adapter_config.json": "bfb215faa4970e9ab9d1b39b8346bd5c9da47bed1b9fc0824228d070d0c2cbab",
}

# Bản CŨ ("curator_stage1_full"). GIỮ LẠI trên đĩa để rollback — đổi ADAPTER_DIR/EXPECTED về
# đây và chạy lại script là quay về model cũ. Không xoá.
ROLLBACK_ADAPTER_DIR = ROOT / "Finetune/Curator-Final/curator-stage1-full-t4/curator_stage1_full/adapter"
ROLLBACK_EXPECTED = {
    "adapter_model.safetensors": "27efca4d6a41246f3977f9c3efe8455c01ed7453001e1bb79063aa48c88b7f79",
    "adapter_config.json": "b22a7c5cebfb93def2d505f357dbb56e4dc3b11d05eb22ed23a258a541011181",
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    for name, expected in EXPECTED.items():
        path = ADAPTER_DIR / name
        if not path.is_file():
            raise SystemExit(f"Thiếu {path} — không upload")
        got = sha(path)
        if got != expected:
            raise SystemExit(f"{name} sha256 lệch:\n  cần {expected}\n  có  {got}\n→ từ chối upload")

    modal_bin = str(Path(sys.executable).with_name("modal"))
    subprocess.run([modal_bin, "volume", "create", VOLUME], check=False)
    for name in (*EXPECTED, "tokenizer_config.json", "tokenizer.json", "chat_template.jinja"):
        path = ADAPTER_DIR / name
        if not path.is_file():
            continue
        subprocess.run(
            [modal_bin, "volume", "put", VOLUME, str(path), f"{REMOTE_DIR}/{name}", "--force"],
            check=True,
        )
    subprocess.run([modal_bin, "volume", "ls", VOLUME, REMOTE_DIR], check=True)
    print(f"đã upload adapter sha256={EXPECTED['adapter_model.safetensors']}")


if __name__ == "__main__":
    main()
