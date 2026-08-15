"""Trích vân giọng (vector 512 chiều) từ một đoạn PCM 16kHz mono, theo yêu cầu.

Dùng CHUNG model embedding với diarization (`settings.diarization_embedding_model`,
xem `diarization.py`), nhưng trích ĐỘC LẬP — không phải bên trong bước cluster của
`OfflineSpeakerDiarization`, mà tại đúng thời điểm thư ký đặt tên cho một `SPEAKER_0x`
(xem `voiceprint_service.py`). sherpa-onnx không giữ lại embedding đã tính trong lúc
diarize — phải trích lại từ audio gốc.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from src.config import get_settings

if TYPE_CHECKING:
    import sherpa_onnx


def mo_hinh_san_sang() -> bool:
    """True nếu file model embedding đã tải về — xem `models_ready()` ở `diarization.py`."""
    return Path(get_settings().diarization_embedding_model).is_file()


class SpeakerEmbeddingExtractor:
    """Bọc `sherpa_onnx.SpeakerEmbeddingExtractor`, nạp model một lần (lazy), dùng lại nhiều lần.

    Không nạp model trong `__init__`: sherpa-onnx nặng, chỉ tốn chi phí này khi thật sự có
    lệnh đặt tên người nói cần trích embedding — không phải mỗi lần import module.
    """

    def __init__(self) -> None:
        self._engine: sherpa_onnx.SpeakerEmbeddingExtractor | None = None

    def _lay_engine(self) -> "sherpa_onnx.SpeakerEmbeddingExtractor":
        if self._engine is not None:
            return self._engine

        import sherpa_onnx

        settings = get_settings()
        if not mo_hinh_san_sang():
            raise FileNotFoundError(
                f"Thiếu model embedding giọng nói: {settings.diarization_embedding_model}"
            )

        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=settings.diarization_embedding_model,
            num_threads=settings.diarization_num_threads,
        )
        if not config.validate():
            raise RuntimeError("Cấu hình model embedding giọng nói không hợp lệ.")

        self._engine = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        return self._engine

    def trich_embedding(self, pcm: np.ndarray, sample_rate: int) -> list[float]:
        """Trích 1 vector đại diện từ đoạn PCM float32 mono đã ghép của MỘT speaker.

        Ném `ValueError` nếu đoạn quá ngắn để trích (sherpa tự báo qua `is_ready`) — người
        gọi (`VoiceprintMatcher`) coi đây là lỗi kỹ thuật, KHÔNG chặn việc đổi tên hiển thị.
        """
        engine = self._lay_engine()
        stream = engine.create_stream()
        stream.accept_waveform(
            sample_rate=sample_rate, waveform=np.asarray(pcm, dtype=np.float32)
        )
        stream.input_finished()

        if not engine.is_ready(stream):
            raise ValueError("Đoạn âm thanh quá ngắn để trích vân giọng.")

        return engine.compute(stream)
