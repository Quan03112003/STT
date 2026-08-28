from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np

from src.db.enums import MeetingStatus
from src.db.models import Meeting, TranscriptSegment, User
from src.services import meeting_canonical_batch_service as service
from src.services.diarization import DiarizationSegment
from src.services.meeting_canonical_batch_service import (
    CanonicalBatchConfig,
    _merged_words,
    _segments_from_words,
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


def test_segments_cut_on_speaker_change_and_real_silence() -> None:
    words = [
        {"text": "Xin", "start_ms": 0, "end_ms": 250, "speaker_id": "SPK_00"},
        {"text": "chào", "start_ms": 300, "end_ms": 600, "speaker_id": "SPK_00"},
        {"text": "mọi", "start_ms": 650, "end_ms": 900, "speaker_id": "SPK_01"},
        {"text": "người", "start_ms": 1_800, "end_ms": 2_100, "speaker_id": "SPK_01"},
    ]

    segments = _segments_from_words(
        words,
        speaker_labels={"SPK_00": "Người nói 1", "SPK_01": "Người nói 2"},
        silence_gap_ms=700,
    )

    assert segments == [
        (0, 600, "Xin chào", "Người nói 1"),
        (650, 900, "mọi", "Người nói 2"),
        (1_800, 2_100, "người", "Người nói 2"),
    ]


def test_batch_diarization_registry_keeps_speakers_stable_across_batches(
    monkeypatch,
    tmp_path,
) -> None:
    meeting_id = uuid.uuid4()
    config = CanonicalBatchConfig(
        enabled=True,
        diarization_enabled=True,
        speaker_match_threshold=0.85,
    )
    monkeypatch.setattr(service, "RECORDING_ROOT", tmp_path)

    first = {
        "batch_index": 0,
        "input_start_ms": 0,
        "words": [
            {"text": "A", "start_ms": 100, "end_ms": 400},
            {"text": "B", "start_ms": 1_100, "end_ms": 1_400},
        ],
    }
    service._apply_batch_diarization(
        meeting_id,
        first,
        turns=[
            DiarizationSegment("LOCAL_0", 0.0, 0.8),
            DiarizationSegment("LOCAL_1", 1.0, 1.8),
        ],
        embeddings={"LOCAL_0": [1.0, 0.0], "LOCAL_1": [0.0, 1.0]},
        config=config,
    )

    second = {
        "batch_index": 1,
        "input_start_ms": 2_000,
        "words": [
            {"text": "B2", "start_ms": 2_100, "end_ms": 2_400},
            {"text": "A2", "start_ms": 3_100, "end_ms": 3_400},
        ],
    }
    service._apply_batch_diarization(
        meeting_id,
        second,
        turns=[
            DiarizationSegment("LOCAL_0", 0.0, 0.8),
            DiarizationSegment("LOCAL_1", 1.0, 1.8),
        ],
        embeddings={"LOCAL_0": [0.01, 0.99], "LOCAL_1": [0.99, 0.01]},
        config=config,
    )

    assert [word["speaker_id"] for word in first["words"]] == ["SPK_00", "SPK_01"]
    assert [word["speaker_id"] for word in second["words"]] == ["SPK_01", "SPK_00"]


def test_finalize_promotes_timestamped_speaker_segments_without_full_stt_rerun(
    db_session,
    monkeypatch,
    tmp_path,
) -> None:
    user = User(email="canonical-speakers@example.com", full_name="Host", password_hash="x")
    db_session.add(user)
    db_session.flush()
    meeting = Meeting(
        host_id=user.id,
        title="Canonical speakers",
        room_name=f"CAN-{uuid.uuid4().hex}",
        status=MeetingStatus.ENDED,
        started_at=datetime.now(UTC),
    )
    db_session.add(meeting)
    db_session.commit()
    meeting_id = meeting.id

    records = [
        {
            "status": "DONE",
            "batch_index": 0,
            "coverage_start_ms": 0,
            "coverage_end_ms": 2_000,
            "audio_seconds_submitted": 2.0,
            "retry_seconds": 0,
            "overlap_ms": 0,
            "cold_start": False,
            "diarization_status": "DONE",
            "words": [
                {"text": "Xin", "start_ms": 100, "end_ms": 400, "speaker_id": "SPK_00"},
                {"text": "chào", "start_ms": 450, "end_ms": 700, "speaker_id": "SPK_00"},
                {"text": "Vâng", "start_ms": 1_100, "end_ms": 1_500, "speaker_id": "SPK_01"},
            ],
        }
    ]
    registry = service.MeetingSpeakerRegistry(threshold=0.8)
    registry.match_or_create([1.0, 0.0], seen_ms=0)
    registry.match_or_create([0.0, 1.0], seen_ms=1_000)

    monkeypatch.setattr(service, "RECORDING_ROOT", tmp_path)
    monkeypatch.setattr(service, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        service,
        "process_available_canonical_audio",
        lambda _meeting_id, final: {
            "enabled": True,
            "available_ms": 2_000,
            "completed_ms": 2_000,
        },
    )
    monkeypatch.setattr(service, "_read_records", lambda _meeting_id: records)
    monkeypatch.setattr(service, "_load_speaker_registry", lambda *_args, **_kwargs: registry)

    result = service.finalize_incremental_canonical(meeting_id)

    assert result["promoted"] is True
    assert result["full_file_rerun"] is False
    rows = (
        db_session.query(TranscriptSegment)
        .filter_by(meeting_id=meeting_id)
        .order_by(TranscriptSegment.start_ms)
        .all()
    )
    assert [(row.text_raw, row.speaker_label) for row in rows] == [
        ("Xin chào", "Người nói 1"),
        ("Vâng", "Người nói 2"),
    ]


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
