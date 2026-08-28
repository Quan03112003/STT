from __future__ import annotations

import uuid
from types import SimpleNamespace

import numpy as np

from src.services import meeting_canonical_batch_service as service
from src.services.meeting_canonical_batch_service import (
    CanonicalBatchConfig,
    _merged_words,
    choose_batch_boundary,
    validate_coverage,
)

CONFIG = CanonicalBatchConfig(enabled=True)


def test_boundary_prefers_silence_near_target() -> None:
    boundary = choose_batch_boundary(
        cursor_ms=0,
        available_ms=36_000,
        speech_intervals=[(0, 27_000), (29_000, 36_000)],
        final=False,
        config=CONFIG,
    )

    assert boundary == (28_000, "silence", 0)


def test_boundary_waits_before_hard_max_without_silence() -> None:
    boundary = choose_batch_boundary(
        cursor_ms=0,
        available_ms=35_500,
        speech_intervals=[(0, 35_500)],
        final=False,
        config=CONFIG,
    )

    assert boundary is None


def test_boundary_forces_overlap_only_at_hard_max() -> None:
    boundary = choose_batch_boundary(
        cursor_ms=10_000,
        available_ms=50_000,
        speech_intervals=[(10_000, 50_000)],
        final=False,
        config=CONFIG,
    )

    assert boundary == (50_000, "hard_max", 1_500)


def test_final_backlog_keeps_regular_batches_then_short_tail() -> None:
    first = choose_batch_boundary(
        cursor_ms=0,
        available_ms=70_000,
        speech_intervals=[(0, 70_000)],
        final=True,
        config=CONFIG,
    )
    tail = choose_batch_boundary(
        cursor_ms=40_000,
        available_ms=70_000,
        speech_intervals=[(0, 70_000)],
        final=True,
        config=CONFIG,
    )

    assert first == (40_000, "hard_max", 1_500)
    assert tail == (70_000, "end_meeting", 0)


def test_coverage_rejects_gap_and_logical_duplicate() -> None:
    gap = validate_coverage(
        [
            {"status": "DONE", "batch_index": 0, "coverage_start_ms": 0, "coverage_end_ms": 20_000},
            {"status": "DONE", "batch_index": 1, "coverage_start_ms": 21_000, "coverage_end_ms": 30_000},
        ],
        30_000,
    )
    duplicate = validate_coverage(
        [
            {"status": "DONE", "batch_index": 0, "coverage_start_ms": 0, "coverage_end_ms": 20_000},
            {"status": "DONE", "batch_index": 1, "coverage_start_ms": 18_000, "coverage_end_ms": 30_000},
        ],
        30_000,
    )

    assert gap["valid"] is False
    assert gap["gaps"] == [(20_000, 21_000)]
    assert duplicate["valid"] is False
    assert duplicate["duplicate_ranges"] == [(18_000, 20_000)]


def test_overlap_words_are_merged_once_in_chronological_order() -> None:
    records = [
        {
            "batch_index": 0,
            "coverage_start_ms": 0,
            "words": [
                {"text": "xin", "start_ms": 18_000, "end_ms": 18_300},
                {"text": "chào", "start_ms": 19_000, "end_ms": 19_400},
            ],
        },
        {
            "batch_index": 1,
            "coverage_start_ms": 20_000,
            "words": [
                {"text": "chào", "start_ms": 19_050, "end_ms": 19_450},
                {"text": "bạn", "start_ms": 20_100, "end_ms": 20_500},
            ],
        },
    ]

    assert [word["text"] for word in _merged_words(records)] == ["xin", "chào", "bạn"]


def test_done_batch_is_idempotent_and_failed_batch_retries_in_place(
    monkeypatch,
    tmp_path,
) -> None:
    from src.services import stt_modal

    meeting_id = uuid.uuid4()
    audio = np.full(16_000, 0.1, dtype=np.float32)
    calls = []

    def transcribe(path):
        calls.append(path)
        if len(calls) == 1:
            raise RuntimeError("temporary Modal failure")
        return (
            [SimpleNamespace(text="xin", start=0.1, end=0.4, confidence=0.9)],
            "xin",
            1.0,
            {"t_gpu_s": 0.2, "container_lanh": False, "model": "test"},
        )

    monkeypatch.setattr(service, "RECORDING_ROOT", tmp_path)
    monkeypatch.setattr(service, "_speech_intervals_ms", lambda samples: [(0, 900)])
    monkeypatch.setattr(stt_modal, "transcribe_file_modal", transcribe)
    kwargs = {
        "batch_index": 0,
        "audio": audio,
        "input_start_ms": 0,
        "coverage_start_ms": 0,
        "coverage_end_ms": 1_000,
        "split_reason": "end_meeting",
        "overlap_ms": 0,
        "prefix_hash": "prefix",
    }

    try:
        service._transcribe_batch(meeting_id, **kwargs)
    except RuntimeError as exc:
        assert str(exc) == "temporary Modal failure"
    else:
        raise AssertionError("first attempt should fail")

    completed = service._transcribe_batch(meeting_id, **kwargs)
    repeated = service._transcribe_batch(meeting_id, **kwargs)

    assert len(calls) == 2
    assert completed == repeated
    assert completed["attempts"] == 2
    assert completed["retry_seconds"] == 1.0
