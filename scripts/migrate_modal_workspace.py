"""Chuyển toàn bộ app Modal của P-034 sang một workspace khác.

    modal token set --token-id ... --token-secret ... --profile=<ten>   # BẠN tự chạy
    .venv/bin/python scripts/migrate_modal_workspace.py --profile concainit452005

VÌ SAO PHẢI UPLOAD ADAPTER TRƯỚC KHI DEPLOY: `p034-curator-qwen` và
`p034-templateparser-v5` đọc LoRA adapter từ Modal Volume, mà Volume KHÔNG đi theo app —
nó thuộc về workspace. Workspace mới luôn bắt đầu với volume rỗng, nên deploy trước rồi
upload sau sẽ có một khoảng container chết ngay ở `@modal.enter()`.

Script này KHÔNG xoá gì ở workspace cũ. Muốn dừng workspace cũ thì tự `modal app stop`
sau khi đã xác minh workspace mới chạy được.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Upload adapter trước, deploy sau. Thứ tự trong list là thứ tự chạy.
UPLOAD_SCRIPTS = [
    ("Curator LoRA", "scripts/upload_curator_qwen_modal.py"),
    ("TemplateParser V5 LoRA", "scripts/upload_templateparser_v5_modal.py"),
]

# (nhãn, file deploy, có smoke health() không)
APPS = [
    ("p034-curator-qwen (L4)", "src/modal/curator_qwen.py", True),
    ("p034-templateparser-v5 (T4)", "src/modal/templateparser_v5.py", True),
    ("p034-stt-gpu (PhoWhisper)", "src/modal/modal_app.py", False),
    ("p034-embed", "src/modal/modal_embed.py", False),
    ("p034-libreoffice", "src/modal/modal_libreoffice.py", False),
]


def chay(cmd: list[str], env: dict, *, nhan: str) -> bool:
    print(f"\n{'=' * 70}\n>>> {nhan}\n    $ {' '.join(cmd)}\n{'=' * 70}", flush=True)
    t0 = time.perf_counter()
    kq = subprocess.run(cmd, env=env)
    ok = kq.returncode == 0
    print(f"<<< {nhan}: {'OK' if ok else 'THẤT BẠI'} ({time.perf_counter() - t0:.1f}s)", flush=True)
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description="Migrate app Modal của P-034 sang workspace khác")
    ap.add_argument("--profile", required=True, help="Tên profile trong ~/.modal.toml")
    ap.add_argument("--skip-upload", action="store_true", help="Bỏ qua bước upload adapter")
    args = ap.parse_args()

    toml = Path.home() / ".modal.toml"
    if not toml.is_file() or f"[{args.profile}]" not in toml.read_text(encoding="utf-8"):
        print(
            f"Không thấy profile '{args.profile}' trong {toml}.\n"
            f"Chạy trước: modal token set --token-id <...> --token-secret <...> "
            f"--profile={args.profile}",
            file=sys.stderr,
        )
        return 2

    env = {**os.environ, "MODAL_PROFILE": args.profile}
    modal_bin = str(Path(sys.executable).with_name("modal"))
    that_bai: list[str] = []

    if not args.skip_upload:
        for nhan, script in UPLOAD_SCRIPTS:
            if not chay([sys.executable, str(ROOT / script)], env, nhan=f"upload {nhan}"):
                that_bai.append(f"upload {nhan}")

    for nhan, file, _ in APPS:
        if not chay([modal_bin, "deploy", str(ROOT / file)], env, nhan=f"deploy {nhan}"):
            that_bai.append(f"deploy {nhan}")

    print(f"\n{'=' * 70}\nSMOKE health() trên workspace '{args.profile}'\n{'=' * 70}")
    for nhan, file, co_smoke in APPS:
        if not co_smoke:
            continue
        if not chay([modal_bin, "run", str(ROOT / file)], env, nhan=f"smoke {nhan}"):
            that_bai.append(f"smoke {nhan}")

    print(f"\n{'=' * 70}")
    if that_bai:
        print("CÓ BƯỚC THẤT BẠI:")
        for x in that_bai:
            print(f"  - {x}")
        return 1
    print(f"XONG. Toàn bộ app đã chạy trên workspace '{args.profile}'.")
    print("Workspace cũ CHƯA bị đụng tới — tự `modal app stop` khi đã yên tâm.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
