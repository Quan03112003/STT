"""Gọi PhoWhisper chạy trên GPU thuê của Modal, thay cho model nạp tại máy.

Đây là phía CLIENT. Phía chạy thật nằm ở `modal_app.py` (thư mục gốc), phải deploy trước:

    modal deploy modal_app.py

VÌ SAO CÓ: máy Mac (M1) không dùng được GPU cho faster-whisper — CTranslate2 chỉ hỗ trợ CPU
và CUDA, không có Metal/MPS. Muốn đo PhoWhisper trên GPU thì phải mượn GPU ở nơi khác.

LỢI ÍCH PHỤ, QUAN TRỌNG HƠN CẢ TỐC ĐỘ GPU:
khi STT chạy ở xa, luồng local chỉ NẰM CHỜ MẠNG chứ không tiêu CPU. Nhờ vậy sherpa được
dùng trọn vẹn CPU máy này. Chạy cả hai trên cùng một máy thì whisper 4 luồng + sherpa 8
luồng = 12 luồng trên 8 nhân, hai bên giành nhau và cả hai cùng chậm.

GỬI FILE NÉN, KHÔNG GỬI PCM: 28 phút audio ở dạng float32 16kHz là ~107 MB, mp3 gốc chỉ
6,6 MB. Modal tự decode lại từ file gốc — cùng nguồn, cùng sample rate, nên mốc thời gian
vẫn nằm trên cùng một trục với bản diarize ở máy local, ghép từ vẫn khớp.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from src.config import get_settings
from src.services.transcription import TimedWord

logger = logging.getLogger(__name__)


class ModalSTTError(RuntimeError):
    """Không gọi được STT trên Modal."""


def transcribe_file_modal(
    audio_path: str | Path,
    on_progress: Callable[[int], None] | None = None,
) -> tuple[list[TimedWord], str, float, dict]:
    """Gửi file lên Modal, nhận về từ kèm mốc thời gian.

    Trả `(words, text, audio_duration_s, so_do)` — `so_do` là các mốc thời gian ĐO BÊN
    TRONG container (t_gpu_s, t_nap_model_s, container_lanh...), để tách bạch thời gian
    GPU chạy thật với thời gian truyền file qua mạng.
    """
    import modal

    settings = get_settings()
    du_lieu = Path(audio_path).read_bytes()

    try:
        lop_gpu = modal.Cls.from_name(settings.modal_app_name, settings.modal_class_name)
    except Exception as exc:
        raise ModalSTTError(
            f"Không tìm thấy app '{settings.modal_app_name}' trên Modal. "
            "Deploy trước bằng: modal deploy modal_app.py"
        ) from exc

    t0 = time.perf_counter()
    kq = None
    try:
        # `.remote_gen()` nhận từng mốc tiến độ đẩy về trong lúc GPU còn đang chạy.
        # Dùng `.remote()` thì chỉ có một cú gọi im lặng, giao diện không biết tới đâu.
        for buoc in lop_gpu().transcribe_stream.remote_gen(
            du_lieu, beam_size=settings.whisper_beam_size
        ):
            if buoc.get("loai") == "tien_do":
                if on_progress:
                    on_progress(int(buoc["phan_tram"]))
            else:
                kq = buoc
    except Exception as exc:
        raise ModalSTTError(f"Gọi Modal thất bại: {exc}") from exc
    t_mang = time.perf_counter() - t0

    if kq is None:
        raise ModalSTTError("Modal không trả về kết quả cuối")

    words = [
        TimedWord(text=w["text"], start=float(w["start"]), end=float(w["end"]))
        for w in kq["words"]
    ]

    so_do = {
        "t_gpu_s": kq["t_gpu_s"],
        "t_decode_s": kq["t_decode_s"],
        "t_nap_model_s": kq["t_nap_model_s"],
        "container_lanh": kq["container_lanh"],
        "gpu": kq["gpu"],
        # Chênh lệch giữa tổng phía client và thời gian chạy trong container = truyền file
        # + hàng đợi + cold start. Tách ra để biết nút cổ chai nằm ở tính toán hay ở mạng.
        "t_tong_client_s": t_mang,
        "t_mang_va_cho_s": t_mang - kq["t_gpu_s"] - kq["t_decode_s"] - kq["t_nap_model_s"],
    }
    logger.info(
        "Modal STT: gpu=%.1fs mạng+chờ=%.1fs lạnh=%s",
        so_do["t_gpu_s"],
        so_do["t_mang_va_cho_s"],
        so_do["container_lanh"],
    )
    return words, kq["text"], float(kq["audio_duration_s"]), so_do
