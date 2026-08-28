from src.services.offline_speaker_registry import MeetingSpeakerRegistry


def test_registry_keeps_stable_label_across_windows():
    registry = MeetingSpeakerRegistry(threshold=0.85)
    first = registry.match_or_create([1.0, 0.0, 0.0], seen_ms=1_000)
    same = registry.match_or_create([0.99, 0.03, 0.0], seen_ms=15_000)
    other = registry.match_or_create([0.0, 1.0, 0.0], seen_ms=16_000)

    assert (first, same, other) == ("SPK_00", "SPK_00", "SPK_01")
    assert registry.labels() == {"SPK_00": "Người nói 1", "SPK_01": "Người nói 2"}
