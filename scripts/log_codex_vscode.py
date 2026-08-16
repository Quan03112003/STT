#!/usr/bin/env python3
"""Collect Codex VS Code prompts and final answers from local rollouts.

Codex CLI supports project lifecycle hooks, but the VS Code app-server does
not reliably execute the same hook command. Both clients still persist local
rollout JSONL files under ``~/.codex/sessions``. This collector converts only
main-thread ``codex_vscode`` conversations belonging to the current repo into
the shared ``.ai-log/session.jsonl`` format.

Usage:
  python scripts/log_codex_vscode.py --auto       # recent 24 hours
  python scripts/log_codex_vscode.py --hours 72
  python scripts/log_codex_vscode.py --all
  python scripts/log_codex_vscode.py --dry-run

Environment overrides:
  CODEX_SESSIONS_DIR  alternate Codex sessions directory
  AI_LOG_DIR          output directory (default: .ai-log)
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator


VN_TZ = timezone(timedelta(hours=7))
DEFAULT_SESSIONS_DIR = Path.home() / ".codex" / "sessions"
SKIPPED_PROMPT_PREFIXES = (
    "<recommended_plugins>",
    "<skills_instructions>",
    "<permissions instructions>",
)


if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def git(*args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", *args], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return ""


def normalize_path(value: str | Path) -> str:
    return str(value).strip().lower().replace("/", "\\").rstrip("\\")


def path_matches_repo(candidate: str, repo_root: Path) -> bool:
    candidate_n = normalize_path(candidate)
    repo_n = normalize_path(repo_root)
    if not candidate_n or not repo_n:
        return False
    return (
        candidate_n == repo_n
        or candidate_n.startswith(repo_n + "\\")
        or repo_n.startswith(candidate_n + "\\")
    )


def parse_timestamp(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def message_text(payload: dict) -> str:
    parts = []
    for item in payload.get("content") or []:
        if item.get("type") in {"input_text", "output_text"}:
            text = item.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "\n".join(parts).strip()


def message_turn_id(payload: dict) -> str:
    metadata = payload.get("internal_chat_message_metadata_passthrough") or {}
    value = metadata.get("turn_id")
    return value if isinstance(value, str) else ""


def read_rollout(path: Path) -> list[dict]:
    records: list[dict] = []
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    records.append(value)
    except OSError:
        return []
    return records


def rollout_metadata(records: list[dict]) -> dict | None:
    for record in records:
        if record.get("type") == "session_meta":
            payload = record.get("payload") or {}
            if payload.get("originator") == "codex_vscode":
                return payload
    return None


def is_main_user_thread(metadata: dict) -> bool:
    source = metadata.get("thread_source")
    return source == "user" or source is None


def iter_rollout_events(
    path: Path, repo_root: Path, cutoff: datetime | None
) -> Iterator[dict]:
    records = read_rollout(path)
    metadata = rollout_metadata(records)
    if not metadata or not is_main_user_thread(metadata):
        return
    if not path_matches_repo(str(metadata.get("cwd") or ""), repo_root):
        return

    session_id = str(metadata.get("session_id") or metadata.get("id") or path.stem)
    model = str(metadata.get("model") or metadata.get("model_provider") or "")

    # Several user-role records can share a turn: Codex injects project and
    # plugin context before the actual user text. Keeping the last record per
    # turn mirrors the UserPromptSubmit hook payload.
    last_user_by_turn: dict[str, dict] = {}
    final_answers: list[dict] = []

    for line_index, record in enumerate(records):
        if record.get("type") != "response_item":
            continue
        payload = record.get("payload") or {}
        if payload.get("type") != "message":
            continue

        timestamp = str(record.get("timestamp") or "")
        timestamp_dt = parse_timestamp(timestamp)
        if cutoff and timestamp_dt and timestamp_dt < cutoff:
            continue

        role = payload.get("role")
        text = message_text(payload)
        if not text:
            continue
        turn_id = message_turn_id(payload) or f"line-{line_index}"
        message_id = str(payload.get("id") or f"{path.stem}-{line_index}")

        item = {
            "timestamp": timestamp,
            "session_id": session_id,
            "turn_id": turn_id,
            "message_id": message_id,
            "model": model,
            "text": text,
            "line_index": line_index,
        }
        if role == "user":
            if text.startswith(SKIPPED_PROMPT_PREFIXES):
                continue
            last_user_by_turn[turn_id] = item
        elif role == "assistant" and payload.get("phase") == "final_answer":
            final_answers.append(item)

    events: list[dict] = []
    for item in last_user_by_turn.values():
        events.append({**item, "event": "UserPromptSubmit"})
    for item in final_answers:
        events.append({**item, "event": "Stop"})
    events.sort(key=lambda item: (item["timestamp"], item["line_index"]))
    yield from events


def get_logged_entry_ids(log_dir: Path) -> set[str]:
    logged: set[str] = set()
    candidates = [log_dir / "session.jsonl"]
    archive_dir = log_dir / "archive"
    if archive_dir.exists():
        candidates.extend(archive_dir.glob("*.jsonl"))

    for path in candidates:
        if not path.exists():
            continue
        try:
            with path.open(encoding="utf-8-sig") as handle:
                for line in handle:
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    entry_id = entry.get("entry_id")
                    if isinstance(entry_id, str) and entry_id:
                        logged.add(entry_id)
        except OSError:
            continue
    return logged


def to_vn_timestamp(value: str) -> str:
    parsed = parse_timestamp(value)
    if parsed is None:
        return datetime.now(VN_TZ).isoformat()
    return parsed.astimezone(VN_TZ).isoformat()


def build_entry(
    event: dict, repo: str, branch: str, commit: str, student: str
) -> dict:
    is_prompt = event["event"] == "UserPromptSubmit"
    return {
        "ts": to_vn_timestamp(event["timestamp"]),
        "tool": "codex-vscode",
        "event": event["event"],
        "entry_id": f"codex-vscode-{event['message_id']}",
        "session_id": event["session_id"],
        "turn_id": event["turn_id"],
        "model": event["model"],
        "repo": repo,
        "branch": branch,
        "commit": commit,
        "student": student,
        "prompt": event["text"][:1000] if is_prompt else "",
        "response_summary": event["text"][:500] if not is_prompt else "",
        "transcript_path": str(event.get("transcript_path") or ""),
    }


def find_rollouts(sessions_dir: Path) -> Iterator[Path]:
    if sessions_dir.exists():
        yield from sessions_dir.rglob("rollout-*.jsonl")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect Codex VS Code prompts from local rollout files."
    )
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sessions-dir", type=Path)
    args = parser.parse_args()

    repo_root_text = git("rev-parse", "--show-toplevel")
    repo_root = Path(repo_root_text) if repo_root_text else Path.cwd()
    sessions_dir = args.sessions_dir or Path(
        os.environ.get("CODEX_SESSIONS_DIR", DEFAULT_SESSIONS_DIR)
    )
    cutoff = None if args.all else datetime.now(timezone.utc) - timedelta(
        hours=args.hours
    )

    log_dir = Path(os.environ.get("AI_LOG_DIR", repo_root / ".ai-log"))
    logged_ids = get_logged_entry_ids(log_dir)

    origin = git("remote", "get-url", "origin")
    repo = origin.rstrip("/").split("/")[-1].removesuffix(".git")
    repo = repo or repo_root.name
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    commit = git("rev-parse", "--short", "HEAD")
    student = git("config", "user.email") or os.environ.get(
        "USERNAME", os.environ.get("USER", "unknown")
    )

    new_entries: list[dict] = []
    for rollout in find_rollouts(sessions_dir):
        for event in iter_rollout_events(rollout, repo_root, cutoff):
            event["transcript_path"] = str(rollout)
            entry = build_entry(event, repo, branch, commit, student)
            if entry["entry_id"] in logged_ids:
                continue
            logged_ids.add(entry["entry_id"])
            new_entries.append(entry)

    new_entries.sort(key=lambda entry: entry["ts"])
    if not new_entries:
        print("[codex-vscode-log] No new VS Code entries.", file=sys.stderr)
        return

    if args.dry_run:
        print(f"[codex-vscode-log] DRY RUN: {len(new_entries)} entries")
        for entry in new_entries:
            text = entry["prompt"] or entry["response_summary"]
            print(f"  {entry['event']}: {text.replace(chr(10), ' ')[:120]}")
        return

    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "session.jsonl").open("a", encoding="utf-8") as handle:
        for entry in new_entries:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    print(
        f"[codex-vscode-log] Logged {len(new_entries)} VS Code entries.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
