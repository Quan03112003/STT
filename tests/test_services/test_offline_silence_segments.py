from dataclasses import dataclass

from src.services.offline_silence_segments import split_turns_on_silence


@dataclass
class Turn:
    speaker: str
    text: str
    start: float
    duration: float


def test_split_turns_by_speaker_and_real_silence_not_punctuation():
    turns = [
        Turn("SPK_00", "câu chưa có dấu", 0.0, 0.4),
        Turn("SPK_00", "vẫn tiếp tục", 0.6, 0.3),
        Turn("SPK_00", "sau khoảng lặng", 1.8, 0.4),
        Turn("SPK_01", "người khác nói", 2.3, 0.5),
    ]

    actual = split_turns_on_silence(
        turns,
        silence_split_s=0.7,
        speaker_labels={"SPK_00": "Người nói 1", "SPK_01": "Người nói 2"},
    )

    assert [(item.speaker_label, item.start_ms, item.end_ms, item.text) for item in actual] == [
        ("Người nói 1", 0, 900, "câu chưa có dấu vẫn tiếp tục"),
        ("Người nói 1", 1800, 2200, "sau khoảng lặng"),
        ("Người nói 2", 2300, 2800, "người khác nói"),
    ]
