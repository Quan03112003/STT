import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path


SCRIPT = Path(__file__).parents[2] / "scripts" / "log_codex_vscode.py"
SPEC = importlib.util.spec_from_file_location("log_codex_vscode", SCRIPT)
assert SPEC and SPEC.loader
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


def write_rollout(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )


def message(role: str, text: str, turn_id: str, *, phase: str | None = None) -> dict:
    payload = {
        "type": "message",
        "id": f"{role}-{turn_id}-{text[:4]}",
        "role": role,
        "content": [
            {"type": "input_text" if role == "user" else "output_text", "text": text}
        ],
        "internal_chat_message_metadata_passthrough": {"turn_id": turn_id},
    }
    if phase:
        payload["phase"] = phase
    return {
        "timestamp": "2026-08-16T05:10:02.883Z",
        "type": "response_item",
        "payload": payload,
    }


def test_collects_actual_prompt_and_final_answer_only(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    rollout = tmp_path / "rollout-test.jsonl"
    write_rollout(
        rollout,
        [
            {
                "type": "session_meta",
                "payload": {
                    "id": "session-1",
                    "originator": "codex_vscode",
                    "thread_source": "user",
                    "cwd": str(repo),
                },
            },
            message("user", "<recommended_plugins>injected", "turn-1"),
            message("user", "Xin chào từ VS Code", "turn-1"),
            message("assistant", "Đang xử lý", "turn-1", phase="commentary"),
            message("assistant", "Đã xong", "turn-1", phase="final_answer"),
        ],
    )

    events = list(collector.iter_rollout_events(rollout, repo, None))

    assert [(event["event"], event["text"]) for event in events] == [
        ("UserPromptSubmit", "Xin chào từ VS Code"),
        ("Stop", "Đã xong"),
    ]


def test_excludes_other_repos_and_subagent_threads(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for name, metadata in (
        ("other", {"cwd": str(tmp_path / "other"), "thread_source": "user"}),
        ("subagent", {"cwd": str(repo), "thread_source": "subagent"}),
    ):
        rollout = tmp_path / f"rollout-{name}.jsonl"
        write_rollout(
            rollout,
            [
                {
                    "type": "session_meta",
                    "payload": {"originator": "codex_vscode", **metadata},
                },
                message("user", "Không được lấy", "turn-1"),
            ],
        )
        assert list(collector.iter_rollout_events(rollout, repo, None)) == []


def test_cutoff_and_archive_deduplication(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    rollout = tmp_path / "rollout-old.jsonl"
    write_rollout(
        rollout,
        [
            {
                "type": "session_meta",
                "payload": {
                    "originator": "codex_vscode",
                    "thread_source": "user",
                    "cwd": str(repo),
                },
            },
            message("user", "Cũ", "turn-old"),
        ],
    )
    cutoff = datetime(2026, 8, 17, tzinfo=timezone.utc)
    assert list(collector.iter_rollout_events(rollout, repo, cutoff)) == []

    archive = tmp_path / ".ai-log" / "archive" / "submitted.jsonl"
    archive.parent.mkdir(parents=True)
    archive.write_text('{"entry_id":"codex-vscode-message-1"}\n', encoding="utf-8")
    assert collector.get_logged_entry_ids(tmp_path / ".ai-log") == {
        "codex-vscode-message-1"
    }
