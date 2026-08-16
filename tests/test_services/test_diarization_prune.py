"""prune_spurious_speakers — gộp role ảo khi auto diarize."""

from src.services.diarization import DiarizationSegment, prune_spurious_speakers


def test_prune_gop_speaker_noi_qua_it():
    segs = [
        DiarizationSegment("SPEAKER_00", 0.0, 20.0),
        DiarizationSegment("SPEAKER_01", 20.0, 40.0),
        DiarizationSegment("SPEAKER_02", 40.0, 42.0),  # 2s — ảo
        DiarizationSegment("SPEAKER_00", 42.0, 60.0),
    ]
    out = prune_spurious_speakers(segs, min_sec=8.0, min_ratio=0.04, merge_gap_s=0.8)
    labels = {s.speaker for s in out}
    assert labels == {"SPEAKER_00", "SPEAKER_01"}
    assert all(s.duration >= 0 for s in out)


def test_prune_giu_khi_du_thoi_luong():
    segs = [
        DiarizationSegment("SPEAKER_00", 0.0, 30.0),
        DiarizationSegment("SPEAKER_01", 30.0, 60.0),
    ]
    out = prune_spurious_speakers(segs, min_sec=8.0, min_ratio=0.04, merge_gap_s=0.8)
    assert {s.speaker for s in out} == {"SPEAKER_00", "SPEAKER_01"}
