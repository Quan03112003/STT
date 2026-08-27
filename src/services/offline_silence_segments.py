"""Phân đoạn transcript offline theo lượt nói và khoảng lặng thực.

Không dùng dấu câu làm ranh giới: PhoWhisper có thể thêm/dời dấu câu. Ranh giới
được quyết định bởi timestamp word, speaker diarization và ngưỡng im lặng.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class TimedSpeakerTurn(Protocol):
    speaker: str
    text: str
    start: float
    duration: float


@dataclass(frozen=True)
class OfflineTranscriptSegment:
    speaker_label: str
    start_ms: int
    end_ms: int
    text: str


def split_turns_on_silence(
    turns: list[TimedSpeakerTurn],
    *,
    silence_split_s: float = 0.7,
    speaker_labels: dict[str, str] | None = None,
) -> list[OfflineTranscriptSegment]:
    """Gộp turn cùng speaker chỉ khi không có khoảng lặng đáng kể.

    ``turns`` đến từ word-timestamp đã align với diarization. Vì vậy hai turn
    cùng speaker cách nhau >= ``silence_split_s`` vẫn phải thành hai segment;
    điều này giữ đúng nhịp hội thoại và là điều kiện để End chỉ reconcile tail.
    """
    if silence_split_s < 0:
        raise ValueError("silence_split_s must be >= 0")

    labels = speaker_labels or {}
    output: list[OfflineTranscriptSegment] = []
    current_speaker: str | None = None
    current_start = 0.0
    current_end = 0.0
    words: list[str] = []

    def flush() -> None:
        nonlocal current_speaker, current_start, current_end, words
        text = " ".join(words).strip()
        if current_speaker is not None and text:
            output.append(
                OfflineTranscriptSegment(
                    speaker_label=labels.get(current_speaker, current_speaker),
                    start_ms=max(0, round(current_start * 1000)),
                    end_ms=max(0, round(current_end * 1000)),
                    text=text,
                )
            )
        current_speaker = None
        words = []

    for turn in sorted(turns, key=lambda item: (item.start, item.duration)):
        text = turn.text.strip()
        if not text:
            continue
        end = max(turn.start, turn.start + turn.duration)
        gap = turn.start - current_end if current_speaker is not None else 0.0
        if (
            current_speaker is None
            or turn.speaker != current_speaker
            or gap >= silence_split_s
        ):
            flush()
            current_speaker = turn.speaker
            current_start = turn.start
            current_end = end
            words = [text]
            continue
        words.append(text)
        current_end = max(current_end, end)

    flush()
    return output
