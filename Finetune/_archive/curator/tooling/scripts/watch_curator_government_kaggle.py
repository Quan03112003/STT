#!/usr/bin/env python3
"""Autonomous watchdog for the Curator Government Kaggle experiments.

Polls one Kaggle kernel at a low frequency, records every observation with a timestamp,
and exits as soon as the kernel reaches a terminal state so the controlling session is
re-invoked. On a terminal state it pulls the output/log into a versioned local directory.

State lives in runs/government_autopilot_state.json and is rewritten atomically, so an
interrupted run can resume without losing the experiment history. No credential is ever
read, printed or stored here - authentication is whatever the Kaggle CLI already has.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # Finetune/curator_finetune
RUNS = ROOT / "runs"
STATE = RUNS / "government_autopilot_state.json"

TERMINAL = {"COMPLETE", "ERROR", "CANCELLED", "CANCEL_ACKNOWLEDGED"}
ACTIVE = {"RUNNING", "QUEUED", "CANCEL_REQUESTED"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_state() -> dict:
    if STATE.is_file():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"experiments": {}, "poll_log": []}


def save_state(state: dict) -> None:
    RUNS.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE)


def kaggle(*args: str, timeout: int = 300) -> tuple[int, str]:
    p = subprocess.run(["kaggle", *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def poll(slug: str) -> str:
    code, out = kaggle("kernels", "status", slug)
    m = re.search(r"KernelWorkerStatus\.(\w+)", out)
    if m:
        return m.group(1).upper()
    if code != 0:
        return f"CLI_ERROR: {out[:200]}"
    return f"UNKNOWN: {out[:200]}"


def fetch_output(slug: str, dest: Path) -> dict:
    dest.mkdir(parents=True, exist_ok=True)
    code, out = kaggle("kernels", "output", slug, "-p", str(dest), timeout=1800)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    return {"returncode": code, "message": out[-1500:], "files": files, "file_count": len(files)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--experiment", required=True, help="e.g. curator_government_v1")
    ap.add_argument("--interval", type=int, default=600)
    ap.add_argument("--max-minutes", type=int, default=720)
    ap.add_argument("--once", action="store_true", help="single poll, no waiting")
    args = ap.parse_args()

    dest = RUNS / args.experiment / "kaggle_output"
    deadline = time.time() + args.max_minutes * 60
    first = True

    while True:
        status = poll(args.slug)
        stamp = now()
        state = load_state()
        exp = state["experiments"].setdefault(args.experiment, {})
        exp.update(kernel_slug=args.slug, status=status, last_poll_at=stamp)
        state["poll_log"] = (state.get("poll_log", []) + [
            {"at": stamp, "experiment": args.experiment, "status": status}])[-500:]
        print(f"[{stamp}] {args.experiment} {args.slug} -> {status}", flush=True)

        terminal = status in TERMINAL or status.startswith(("CLI_ERROR", "UNKNOWN"))
        if status in TERMINAL:
            got = fetch_output(args.slug, dest)
            exp["output_path"] = str(dest)
            exp["output_fetch"] = got
            exp["terminal_at"] = stamp
            print(f"[{stamp}] terminal state; fetched {got['file_count']} file(s) -> {dest}",
                  flush=True)
        save_state(state)

        if terminal or args.once:
            return 0
        if time.time() > deadline:
            print(f"[{now()}] watchdog deadline reached, still {status}", flush=True)
            return 3
        # Low-frequency polling on purpose: Kaggle state changes over tens of minutes.
        time.sleep(args.interval if not first else max(60, args.interval // 2))
        first = False


if __name__ == "__main__":
    raise SystemExit(main())
