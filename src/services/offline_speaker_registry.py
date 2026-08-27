"""Speaker registry stateful cho một offline meeting.

Nhận embedding của cluster diarization từng window và map về nhãn ổn định
SPK_00/SPK_01...; không cố gán danh tính thật của người nói.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class RegisteredSpeaker:
    speaker_id: str
    centroid: np.ndarray
    sample_count: int = 1
    last_seen_ms: int = 0


@dataclass
class MeetingSpeakerRegistry:
    threshold: float
    speakers: list[RegisteredSpeaker] = field(default_factory=list)

    def match_or_create(self, embedding: list[float], *, seen_ms: int) -> str:
        vector = np.asarray(embedding, dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        if vector.size == 0 or norm == 0:
            raise ValueError("speaker embedding rỗng")
        vector /= norm
        best: RegisteredSpeaker | None = None
        best_similarity = -1.0
        for speaker in self.speakers:
            similarity = float(np.dot(vector, speaker.centroid))
            if similarity > best_similarity:
                best, best_similarity = speaker, similarity
        if best is None or best_similarity < self.threshold:
            speaker = RegisteredSpeaker(f"SPK_{len(self.speakers):02d}", vector, last_seen_ms=seen_ms)
            self.speakers.append(speaker)
            return speaker.speaker_id
        merged = best.centroid * best.sample_count + vector
        best.centroid = merged / np.linalg.norm(merged)
        best.sample_count += 1
        best.last_seen_ms = seen_ms
        return best.speaker_id

    def labels(self) -> dict[str, str]:
        return {speaker.speaker_id: f"Người nói {index + 1}" for index, speaker in enumerate(self.speakers)}

    def to_dict(self) -> dict:
        return {
            "threshold": self.threshold,
            "speakers": [
                {
                    "speaker_id": speaker.speaker_id,
                    "centroid": speaker.centroid.tolist(),
                    "sample_count": speaker.sample_count,
                    "last_seen_ms": speaker.last_seen_ms,
                }
                for speaker in self.speakers
            ],
        }

    @classmethod
    def from_dict(cls, payload: dict, *, default_threshold: float) -> MeetingSpeakerRegistry:
        registry = cls(threshold=float(payload.get("threshold", default_threshold)))
        for item in payload.get("speakers", []):
            centroid = np.asarray(item["centroid"], dtype=np.float32)
            norm = float(np.linalg.norm(centroid))
            if not centroid.size or not norm:
                continue
            registry.speakers.append(
                RegisteredSpeaker(
                    speaker_id=str(item["speaker_id"]),
                    centroid=centroid / norm,
                    sample_count=max(1, int(item.get("sample_count", 1))),
                    last_seen_ms=max(0, int(item.get("last_seen_ms", 0))),
                )
            )
        return registry
