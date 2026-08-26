"""Verify local V5 files and print/run reproducible Modal Volume upload commands."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "Finetune/templateparser_v5"
VOLUME = "p034-templateparser-models"
EXPECTED = "d18ebf311f6b7f25fb0cbef40bba85dbdfef11318dedd30a8c1fbc7acb728c4f"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    adapter = MODEL / "artifacts/adapter_model.safetensors"
    config = MODEL / "adapter_config.json"
    if not adapter.is_file() or not config.is_file():
        raise SystemExit("Missing TemplateParser V5 adapter/config; refusing to upload")
    if sha(adapter) != EXPECTED:
        raise SystemExit("Adapter SHA256 mismatch; refusing to upload")
    modal_bin = str(Path(sys.executable).with_name("modal"))
    subprocess.run([modal_bin, "volume", "create", VOLUME], check=False)
    subprocess.run(
        [modal_bin, "volume", "put", VOLUME, str(adapter), "/templateparser_v5/adapter_model.safetensors", "--force"],
        check=True,
    )
    subprocess.run(
        [modal_bin, "volume", "put", VOLUME, str(config), "/templateparser_v5/adapter_config.json", "--force"],
        check=True,
    )
    subprocess.run([modal_bin, "volume", "ls", VOLUME, "/templateparser_v5"], check=True)
    print(f"uploaded adapter sha256={EXPECTED}")


if __name__ == "__main__":
    main()
