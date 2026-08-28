"""Conservative cross-file speaker suggestions from diarized audio turns.

This module never confirms identity. It stores a reviewable Person candidate and score; only the
existing manual transcript update flow may promote it to ``speaker_person_id``.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict

import numpy as np
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.logging import get_logger
from src.db.models import Person, TranscriptSegment
from src.services.speaker_embedding import SpeakerEmbeddingExtractor, mo_hinh_san_sang
from src.services.voiceprint_service import PersonCandidate, VoiceprintMatcher

logger = get_logger(__name__)

_SPEAKER_LABEL = re.compile(r"^speaker[_\s-]?\d+$", re.IGNORECASE)
_SAMPLE_RATE = 16_000
_MIN_SEGMENT_SAMPLES = int(0.75 * _SAMPLE_RATE)
_MIN_TOTAL_SAMPLES = 3 * _SAMPLE_RATE
_MAX_TOTAL_SAMPLES = 30 * _SAMPLE_RATE


def _aggregate_speaker_audio(
    pcm: np.ndarray,
    segments: list[TranscriptSegment],
) -> np.ndarray | None:
    """Join useful diarized turns, requiring 3s and capping model input at 30s."""
    chunks: list[np.ndarray] = []
    used = 0
    for segment in sorted(segments, key=lambda item: (item.start_ms, item.id)):
        start = max(0, int(segment.start_ms / 1000 * _SAMPLE_RATE))
        end = min(len(pcm), int(segment.end_ms / 1000 * _SAMPLE_RATE))
        chunk = np.asarray(pcm[start:end], dtype=np.float32)
        if len(chunk) < _MIN_SEGMENT_SAMPLES:
            continue
        remaining = _MAX_TOTAL_SAMPLES - used
        if remaining <= 0:
            break
        chunks.append(chunk[:remaining])
        used += min(len(chunk), remaining)

    if used < _MIN_TOTAL_SAMPLES:
        return None
    return np.concatenate(chunks)


def _best_unambiguous_candidate(
    candidates: list[PersonCandidate],
    *,
    review_threshold: float,
    min_margin: float,
) -> PersonCandidate | None:
    if not candidates or candidates[0].similarity < review_threshold:
        return None
    if len(candidates) > 1 and candidates[0].similarity - candidates[1].similarity < min_margin:
        return None
    return candidates[0]


def _merge_prior_candidates(
    db: Session,
    matcher: VoiceprintMatcher,
    embedding: list[float],
    candidates: list[PersonCandidate],
    prior_person_ids: set[uuid.UUID],
) -> list[PersonCandidate]:
    """Keep profiles visible across the brief delete/recreate window of retranscription."""
    by_id = {candidate.person_id: candidate for candidate in candidates}
    missing_ids = prior_person_ids - set(by_id)
    if missing_ids:
        for person in db.scalars(select(Person).where(Person.id.in_(missing_ids))):
            if person.embedding is None:
                continue
            by_id[person.id] = PersonCandidate(
                person_id=person.id,
                full_name=person.full_name,
                similarity=matcher._cosine(embedding, person.embedding),
            )
    return sorted(by_id.values(), key=lambda candidate: candidate.similarity, reverse=True)


def suggest_identities_for_job(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    audio_path: str,
    *,
    prior_person_ids: set[uuid.UUID] | None = None,
) -> int:
    """Persist conservative suggestions for anonymous diarization labels."""
    if not mo_hinh_san_sang():
        logger.info("Bỏ qua nhận dạng speaker xuyên file: thiếu model embedding")
        return 0

    from faster_whisper.audio import decode_audio

    pcm = decode_audio(audio_path, sampling_rate=_SAMPLE_RATE)
    return suggest_identities_from_pcm(
        db,
        user_id,
        job_id,
        pcm,
        prior_person_ids=prior_person_ids,
    )


def suggest_identities_from_pcm(
    db: Session,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    pcm: np.ndarray,
    *,
    prior_person_ids: set[uuid.UUID] | None = None,
) -> int:
    rows = list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.job_id == job_id)
            .order_by(TranscriptSegment.start_ms, TranscriptSegment.id)
        )
    )
    grouped: dict[str, list[TranscriptSegment]] = defaultdict(list)
    for row in rows:
        label = (row.speaker_label or "").strip()
        if label and _SPEAKER_LABEL.fullmatch(label):
            grouped[label.casefold()].append(row)

    if not grouped:
        return 0

    settings = get_settings()
    extractor = SpeakerEmbeddingExtractor()
    matcher = VoiceprintMatcher(db, user_id)
    matched = 0

    for normalized_label, segments in grouped.items():
        try:
            speech = _aggregate_speaker_audio(pcm, segments)
            if speech is None:
                logger.info("Speaker %s quá ngắn để nhận dạng xuyên file", normalized_label)
                continue
            embedding = extractor.trich_embedding(speech, _SAMPLE_RATE)
            candidates = matcher.tim_ung_vien(embedding, top_k=settings.voiceprint_top_k)
            if prior_person_ids:
                candidates = _merge_prior_candidates(
                    db,
                    matcher,
                    embedding,
                    candidates,
                    prior_person_ids,
                )[: settings.voiceprint_top_k]
            best = _best_unambiguous_candidate(
                candidates,
                review_threshold=settings.voiceprint_review_threshold,
                min_margin=settings.voiceprint_min_margin,
            )
            if best is None:
                continue

            db.execute(
                update(TranscriptSegment)
                .where(TranscriptSegment.id.in_([segment.id for segment in segments]))
                .values(
                    speaker_suggested_person_id=best.person_id,
                    speaker_match_confidence=best.similarity,
                )
            )
            matched += 1
            logger.info(
                "Gợi ý speaker xuyên file label=%s person_id=%s similarity=%.3f",
                normalized_label,
                best.person_id,
                best.similarity,
            )
        except Exception:
            logger.warning(
                "Không tạo được gợi ý voiceprint cho %s; giữ nhãn ẩn danh",
                normalized_label,
                exc_info=True,
            )

    db.flush()
    return matched
