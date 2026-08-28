#!/usr/bin/env python3
"""Mock test for Stage-B key rotation, resume and quota-exhaustion behaviour.

Uses a fake Gemini client. No real API call, no real quota consumed.

Scenarios:
  1. KEY_A ok for 2 batches, then RESOURCE_EXHAUSTED -> KEY_B finishes the rest.
     Asserts: no completed batch reprocessed, current batch retried on KEY_B,
     outputs unique, no secret on disk.
  2. Simulated interruption -> --resume continues without re-calling completed records.
  3. KEY_A and KEY_B both exhausted -> clean stop, pending work preserved.
"""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SECRETS = {"KEY_A_SECRET_VALUE", "KEY_B_SECRET_VALUE"}

HARNESS = r'''
import os, json, sys, types
from pathlib import Path
sys.path.insert(0, str(Path(os.environ["MOCK_REPO"]) / "scripts"))

MODE = os.environ["MOCK_MODE"]
STATE = Path(os.environ["MOCK_STATE"])
CALLS = Path(os.environ["MOCK_CALLS"])

class _Q(Exception):
    def __init__(self): super().__init__("429 RESOURCE_EXHAUSTED: quota exceeded")

class _Models:
    def __init__(self, key): self.key = key
    def generate_content(self, *, model, contents, config):
        st = json.loads(STATE.read_text()) if STATE.is_file() else {"ok_by_key": {}}
        n = st["ok_by_key"].get(self.key, 0)
        prompt = contents[-1]
        ids = [l.split("id: ",1)[1].strip() for l in prompt.splitlines() if l.startswith("--- id: ")]
        with open(CALLS, "a") as f:
            f.write(json.dumps({"key": self.key, "ids": ids}) + "\n")
        if MODE == "rotate":
            if self.key == "KEY_A_SECRET_VALUE" and n >= 2: raise _Q()
        elif MODE == "all_exhausted":
            raise _Q()
        st["ok_by_key"][self.key] = n + 1
        STATE.write_text(json.dumps(st))
        segs = [{"id": i, "text": f"mock transcript {i}", "uncertain": False,
                 "uncertain_spans": [], "boundary_uncertain": False} for i in ids]
        return types.SimpleNamespace(text=json.dumps({"segments": segs}))

class Client:
    def __init__(self, api_key=None, **kw): self.models = _Models(api_key)

fake = types.ModuleType("google.genai")
fake.Client = Client
ft = types.ModuleType("google.genai.types")
class _P:
    @staticmethod
    def from_bytes(data=None, mime_type=None): return {"audio": len(data or b"")}
ft.Part = _P
ft.GenerateContentConfig = lambda **kw: kw
ft.HttpOptions = lambda **kw: kw
fake.types = ft
import google
sys.modules["google.genai"] = fake
sys.modules["google.genai.types"] = ft

import run_government_gold_stage_b as R
sys.exit(R.main())
'''


def run(args, env, tmp):
    h = tmp / "harness.py"
    h.write_text(HARNESS)
    e = dict(os.environ); e.update(env)
    return subprocess.run([sys.executable, str(h), *args], capture_output=True, text=True, env=e,
                          cwd=str(REPO_ROOT))


def scan_secret(root: Path) -> list[str]:
    hits = []
    for p in root.rglob("*"):
        if p.is_file():
            try: t = p.read_text(errors="ignore")
            except Exception: continue
            for s in SECRETS:
                if s in t: hits.append(f"{p}:{s[:6]}...")
    return hits


def main() -> int:
    out = REPO_ROOT / "Finetune/curator_finetune/data/government_v1/gold_stage_b"
    backup = None
    if out.exists() and any(out.iterdir()):
        backup = Path(tempfile.mkdtemp()) / "bk"; shutil.copytree(out, backup)
    for f in out.glob("*"):
        f.unlink()

    tmp = Path(tempfile.mkdtemp(prefix="stage_b_mock_"))
    state, calls = tmp / "state.json", tmp / "calls.jsonl"
    base = {"MOCK_STATE": str(state), "MOCK_CALLS": str(calls), "MOCK_REPO": str(REPO_ROOT),
            "GEMINI_API_KEYS": "KEY_A_SECRET_VALUE,KEY_B_SECRET_VALUE", "GEMINI_MODEL": "mock-model"}
    fails = []

    # -- 1. rotation
    r = run(["--max-batches", "6"], {**base, "MOCK_MODE": "rotate"}, tmp)
    if not calls.is_file():
        print("HARNESS PRODUCED NO CALLS")
        print("STDOUT:", r.stdout[-3000:])
        print("STDERR:", r.stderr[-3000:])
        return 1
    cl = [json.loads(l) for l in calls.read_text().splitlines() if l.strip()]
    a_ok = [c for c in cl if c["key"] == "KEY_A_SECRET_VALUE"]
    b_ok = [c for c in cl if c["key"] == "KEY_B_SECRET_VALUE"]
    print(f"[1] rotation: exit={r.returncode} calls_A={len(a_ok)} calls_B={len(b_ok)} "
          f"rotated={'[key rotation]' in r.stdout}")
    if not b_ok: fails.append("no rotation to KEY_B")
    if "[key rotation]" not in r.stdout: fails.append("rotation not reported")
    # the batch KEY_A failed on must be retried on KEY_B (same ids), not skipped
    failed_ids = a_ok[-1]["ids"] if a_ok else []
    if failed_ids and failed_ids != b_ok[0]["ids"]: fails.append("failed batch not retried on next key")
    # no completed batch reprocessed
    seen, dup = set(), []
    for c in cl:
        k = tuple(c["ids"])
        if c["key"] == "KEY_B_SECRET_VALUE" and k in seen and k != tuple(failed_ids): dup.append(k)
        if c["key"] == "KEY_A_SECRET_VALUE": seen.add(k)
    if dup: fails.append(f"completed batch reprocessed: {dup}")

    got1 = {r_["sample_id"] for f in out.glob("*.jsonl") if f.name != "api_run_log.jsonl"
            for r_ in [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
            if r_.get("gemini_audio_candidate")}
    print(f"    persisted labels after run 1: {len(got1)}")

    # -- 2. resume must not re-call completed records
    calls.unlink()
    r2 = run(["--resume", "--max-batches", "3"], {**base, "MOCK_MODE": "rotate"}, tmp)
    cl2 = [json.loads(l) for l in calls.read_text().splitlines() if l.strip()] if calls.is_file() else []
    recalled = [i for c in cl2 for i in c["ids"] if i in got1]
    print(f"[2] resume: exit={r2.returncode} new_calls={len(cl2)} recalled_completed={len(recalled)}")
    if recalled: fails.append(f"resume re-called {len(recalled)} completed records")
    got2 = {r_["sample_id"] for f in out.glob("*.jsonl") if f.name != "api_run_log.jsonl"
            for r_ in [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
            if r_.get("gemini_audio_candidate")}
    if not got1 <= got2: fails.append("earlier labels lost after resume")

    # -- 3. all keys exhausted -> clean stop, nothing lost
    calls.unlink(missing_ok=True); state.unlink(missing_ok=True)
    r3 = run(["--resume", "--max-batches", "2"], {**base, "MOCK_MODE": "all_exhausted"}, tmp)
    print(f"[3] all exhausted: exit={r3.returncode} "
          f"msg={'ALL_CONFIGURED_GEMINI_KEYS_EXHAUSTED' in r3.stdout}")
    if r3.returncode != 3: fails.append(f"quota exit code {r3.returncode} != 3")
    if "ALL_CONFIGURED_GEMINI_KEYS_EXHAUSTED" not in r3.stdout: fails.append("no exhaustion message")
    got3 = {r_["sample_id"] for f in out.glob("*.jsonl") if f.name != "api_run_log.jsonl"
            for r_ in [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
            if r_.get("gemini_audio_candidate")}
    if not got2 <= got3: fails.append("labels lost on quota exhaustion")
    fail_rows = [json.loads(l) for l in (out / "failed_audio_labels.jsonl").read_text().splitlines()
                 if l.strip()] if (out / "failed_audio_labels.jsonl").is_file() else []
    if fail_rows: fails.append(f"{len(fail_rows)} records wrongly marked FAILED on quota")

    # -- 4. no secret persisted
    leaks = scan_secret(out)
    print(f"[4] secret scan: {'CLEAN' if not leaks else leaks}")
    if leaks: fails.append(f"API key written to disk: {leaks}")

    for f in out.glob("*"): f.unlink()
    if backup:
        for f in backup.glob("*"): shutil.copy2(f, out / f.name)
    shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fails:
        for f in fails: print("FAIL:", f)
        return 1
    print("ALL ROTATION TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
