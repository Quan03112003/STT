"""Kiểm tra artifact Risk Assessor V2.3 dưới local rồi đẩy lên Modal Volume.

Chạy MỘT LẦN trước `modal deploy src/modal/risk_assessor_v23.py`:

    modal profile activate chirio2tien
    .venv/bin/python scripts/upload_risk_assessor_v23_modal.py

Chốt sha256 ngay trong script (giống `upload_curator_qwen_modal.py`): adapter + heads là thứ
quyết định P(Need-Curator), mà ngưỡng 0.29 được đóng băng TRÊN CHÍNH bộ trọng số này. Đẩy
nhầm một checkpoint khác nghĩa là ngưỡng không còn ý nghĩa gì nữa — thà dừng còn hơn.

CHỈ đẩy đúng 3 thứ model cần: `lora/`, `heads.pt`, `tokenizer/`. KHÔNG đẩy `history.json`,
`dev_metrics.json`, log train — chúng không tham gia inference.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / "Finetune/curator_finetune/kaggle_risk_assessor/output_v23/risk_assessor_qwen3b"
VOLUME = "p034-risk-assessor-models"
REMOTE_DIR = "/risk_assessor_v23"

# Đường dẫn tương đối trong artifact -> sha256 bắt buộc.
EXPECTED = {
    "heads.pt": "fc184deeecdffdaf2d6ceb341ef1aeeee16c9756863fa6fca9123bc2532ba69c",
    "lora/adapter_model.safetensors": "039182071b7373a2d7abb133c6ffea533bf2d10c841aa83691003a13bb2b43d3",
    "lora/adapter_config.json": "3612ac4a96da0fbce00f675a8c48ed960f78399133d6d6fb139e7be21c181c37",
    "tokenizer/tokenizer.json": "eebd9c029073eb5ba19362dbf135000e52b3b3a51cc873df3b5c8f1b7640070e",
    "tokenizer/tokenizer_config.json": "d9bf1d78a80bad5eb65b83c2608910e3be00a9d3250c8153a5a393ad1257e1d6",
    "tokenizer/chat_template.jinja": "cd8e9439f0570856fd70470bf8889ebd8b5d1107207f67a5efb46e342330527f",
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    for name, expected in EXPECTED.items():
        path = ARTIFACT_DIR / name
        if not path.is_file():
            raise SystemExit(f"Thiếu {path} — không upload")
        got = sha(path)
        if got != expected:
            raise SystemExit(
                f"{name} sha256 lệch:\n  cần {expected}\n  có  {got}\n→ từ chối upload"
            )
    print(f"Đã xác minh {len(EXPECTED)} file artifact ✅")

    modal_bin = str(Path(sys.executable).with_name("modal"))
    subprocess.run([modal_bin, "volume", "create", VOLUME], check=False)
    for name in EXPECTED:
        path = ARTIFACT_DIR / name
        subprocess.run(
            [modal_bin, "volume", "put", VOLUME, str(path), f"{REMOTE_DIR}/{name}", "--force"],
            check=True,
        )
    print(f"\nĐã đẩy artifact lên volume {VOLUME}{REMOTE_DIR}")
    print("Bước tiếp: modal deploy src/modal/risk_assessor_v23.py")


if __name__ == "__main__":
    main()
