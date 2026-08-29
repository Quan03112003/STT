"""Regression tests for the AudioJob transcript-edit HTTP path."""

import pytest

from src.db.enums import AudioJobStatus
from src.db.models import AudioJob, TranscriptSegment, User


@pytest.mark.asyncio
async def test_put_transcript_accepts_long_human_edit_and_preserves_metadata(api, db_session):
    register = await api.post(
        "/api/v1/auth/register",
        json={
            "email": "long-transcript@example.com",
            "password": "matkhau-rat-manh",
            "full_name": "Thư Ký",
        },
    )
    assert register.status_code == 201
    token = register.json()["access_token"]
    user = db_session.query(User).one()

    job = AudioJob(
        user_id=user.id,
        title="Bản ghi dài",
        status=AudioJobStatus.DONE,
        source_object_key="audio/long.mp3",
    )
    db_session.add(job)
    db_session.flush()
    segment = TranscriptSegment(
        job_id=job.id,
        start_ms=12_000,
        end_ms=42_000,
        text_raw="nội dung PhoWhisper gốc",
        text_cleaned="nội dung Curator trước đó",
        text_cleaned_by="curator",
        speaker_label="SPEAKER_02",
        confidence=0.42,
        needs_review=True,
        words=[{"text": "nội", "start_ms": 12_000, "end_ms": 12_200, "p": 0.42}],
    )
    db_session.add(segment)
    db_session.commit()

    long_text = ("nội dung chỉnh sửa của con người " * 240).strip()
    assert len(long_text) > 5_000

    response = await api.put(
        f"/api/v1/voice/jobs/{job.id}/transcript",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "segments": [{"id": str(segment.id), "text": long_text}],
            "speaker_names": {},
        },
    )

    assert response.status_code == 200, response.json()
    db_session.refresh(segment)
    assert segment.text_cleaned == long_text
    assert segment.text_cleaned_by == "human"
    assert segment.needs_review is False
    assert segment.text_raw == "nội dung PhoWhisper gốc"
    assert segment.start_ms == 12_000
    assert segment.end_ms == 42_000
    assert segment.speaker_label == "SPEAKER_02"
    assert segment.confidence == 0.42
    assert segment.words == [
        {"text": "nội", "start_ms": 12_000, "end_ms": 12_200, "p": 0.42},
    ]
