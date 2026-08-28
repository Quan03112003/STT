from scripts.benchmark_streaming_asr_replay import error_rate, matrix, summarize
from src.services.streaming_asr_config import StreamingASRConfig


def test_error_rate_is_zero_for_exact_text():
    assert error_rate("Đồng ý", "Đồng ý") == 0
    assert error_rate("Đồng ý", "Đồng ý", characters=True) == 0


def test_matrix_changes_one_controlled_variable_per_profile():
    base = StreamingASRConfig()
    profiles = dict(matrix(base))
    assert profiles["beam_1"].decoder.beam_size == 1
    assert profiles["beam_1"].vad == base.vad
    assert profiles["condition_previous_true"].decoder.condition_on_previous_text
    assert profiles["rms_vad"].vad.engine == "rms"
    assert profiles["partial_1000ms"].partial.min_context_ms == 1000


def test_empty_summary_has_finite_reprocess_ratio():
    report = summarize("empty", [])
    assert report["aggregate"]["stt_reprocess_ratio"] == 0.0
