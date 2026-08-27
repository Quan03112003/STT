""" Tiến trình Worker xử lý Redis Stream STT thời gian thực (Streaming STT Worker).

Chạy worker:
    python scripts/streaming_stt_worker.py

Chức năng:
    - Quét và đọc các audio chunk PCM 16kHz từ Redis Streams (meeting:*:participant:*:audio)
    - Gom buffer audio thành window inference 5s-10s (hoặc khi nhận marker END)
    - Trích xuất giọng nói qua PhoWhisper STT (Modal GPU / Local engine)
    - Đẩy kết quả Live Transcript về Redis Pub/Sub và lưu vết sequence
"""

from __future__ import annotations

import base64
import logging
import os
import sys
import threading
import time
import uuid

import numpy as np

# Thêm root dir vào sys.path để import module src
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.db.models import User
from src.db.session import SessionLocal
from src.queue import get_redis
from src.services.meeting_stream_service import (
    CONSUMER_GROUP_NAME,
    publish_live_transcript,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("streaming_stt_worker")

WORKER_ID = f"worker-{os.getpid()}"
SAMPLE_RATE = 16000
MIN_BUFFER_SECONDS = 1.5  # Giảm từ 3s → 1.5s để STT chạy sớm hơn (PhoWhisper vẫn nhận dạng tốt với 1.5s)
MAX_BUFFER_SECONDS = 8.0  # Giảm từ 10s → 8s để không tích trữ quá nhiều trước khi inference

# In-memory buffer lưu trữ PCM tạm cho từng stream key: stream_key -> list of pcm samples
audio_buffers: dict[str, dict] = {}


def pcm_base64_to_float32(pcm_base64_str: str) -> np.ndarray:
    """Chuyển chuỗi pcm_base64 (Int16) thành mảng numpy float32 chuẩn hoá [-1.0, 1.0]."""
    raw_bytes = base64.b64decode(pcm_base64_str)
    int16_samples = np.frombuffer(raw_bytes, dtype=np.int16)
    return int16_samples.astype(np.float32) / 32768.0


def _pcm_to_wav_bytes(pcm_float32: np.ndarray) -> bytes:
    """Mã hoá mảng float32 [-1,1] 16kHz thành WAV PCM 16-bit mono (stdio `wave`)."""
    import io
    import wave

    int16 = np.clip(pcm_float32, -1.0, 1.0)
    int16 = (int16 * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(int16.tobytes())
    return buf.getvalue()


def _transcribe_modal(pcm_float32: np.ndarray) -> str:
    """Gọi PhoWhisper trên Modal GPU (`transcribe_stream`) — đúng PLAN A Stage 4.

    Modal app chỉ nhận `audio_bytes` (WAV) — encode PCM buffer → WAV rồi gọi
    `transcribe_stream.remote_gen`, ghép text từ `words` trả về.
    """
    import modal
    from src.config import get_settings

    settings = get_settings()
    wav_bytes = _pcm_to_wav_bytes(pcm_float32)
    lop_gpu = modal.Cls.from_name(
        settings.modal_app_name,
        settings.modal_class_name,
        environment_name=settings.modal_environment,
    )
    worker = lop_gpu()
    kq = None
    for buoc in worker.transcribe_stream.remote_gen(
        wav_bytes,
        beam_size=settings.whisper_beam_size,
        language="vi",
    ):
        if buoc.get("loai") == "ket_qua":
            kq = buoc
    if kq is None:
        raise RuntimeError("Modal khong tra ve ket qua")
    words = list(kq.get("words") or [])
    text = " ".join(str(w.get("text") or "") for w in words).strip()
    return text


def transcribe_window(pcm_float32: np.ndarray, time_offset: float) -> str:
    """Stage 4: STT window audio — ưu tiên PhoWhisper trên **Modal GPU** khi
    `STT_BACKEND=modal` (đúng PLAN), tự fallback engine local nếu Modal lỗi."""
    from src.config import get_settings

    settings = get_settings()
    if settings.stt_backend == "modal":
        try:
            text = _transcribe_modal(pcm_float32)
            if text:
                return text
        except Exception as exc:
            logger.warning("Modal STT loi (%s) — fallback engine local", exc)

    from src.services.transcription import transcribe_array

    stt_result = transcribe_array(pcm_float32, time_offset=time_offset)
    if hasattr(stt_result, "text"):
        return stt_result.text.strip()
    if isinstance(stt_result, dict):
        return stt_result.get("text", "").strip()
    return str(stt_result).strip()


def process_stream_chunk(
    r,
    db,
    stream_key: str,
    message_id: str,
    data: dict,
):
    """Xử lý từng chunk tin nhắn đọc từ Redis Stream."""
    try:
        meeting_id_str = stream_key.split(":")[1]
        participant_id_str = stream_key.split(":")[3]
        meeting_id = uuid.UUID(meeting_id_str)
        participant_id = uuid.UUID(participant_id_str)
    except Exception as e:
        logger.error("Lỗi parse stream key %s: %s", stream_key, e)
        return

    is_end = data.get(b"is_end", b"0").decode() == "1"
    pcm_base64_str = data.get(b"pcm_base64", b"").decode()
    sequence = int(data.get(b"sequence", b"0").decode())
    start_ms = int(data.get(b"start_ms", b"0").decode())
    end_ms = int(data.get(b"end_ms", b"0").decode())

    buffer_info = audio_buffers.setdefault(stream_key, {
        "samples": [],
        "start_ms": start_ms,
        "end_ms": end_ms,
        "last_seq": sequence,
        "msg_ids": [],  # Stage 14 fix: mọi chunk đã gom vào buffer phải được ACK khi xử lý
    })
    buffer_info["msg_ids"].append(message_id)

    if pcm_base64_str:
        samples = pcm_base64_to_float32(pcm_base64_str)
        buffer_info["samples"].append(samples)
        buffer_info["end_ms"] = end_ms
        buffer_info["last_seq"] = sequence

    total_samples = sum(len(s) for s in buffer_info["samples"])
    duration_sec = total_samples / SAMPLE_RATE

    # Nếu chưa đủ 3 giây và chưa phải đoạn cuối (is_end), tiếp tục gom buffer
    if duration_sec < MIN_BUFFER_SECONDS and not is_end:
        return

    # Nếu buffer đã có dữ liệu âm thanh -> Gọi STT
    if total_samples > 0:
        full_audio = np.concatenate(buffer_info["samples"])
        logger.info(
            "Goi STT cho meeting=%s user=%s duration=%.2fs (seq %d)",
            meeting_id,
            participant_id,
            duration_sec,
            sequence,
        )

        try:
            # Tra cứu tên người dùng hiển thị từ DB
            user = db.query(User).filter(User.id == participant_id).first()
            speaker_name = user.full_name if user else "Participant"

            # Stage 4 (PLAN A): gọi PhoWhisper — Modal GPU nếu STT_BACKEND=modal,
            # fallback engine local (transcribe_array) khi Modal lỗi.
            text = transcribe_window(
                full_audio,
                time_offset=buffer_info["start_ms"] / 1000.0,
            )

            if text:
                logger.info("-> Transcript [%s]: %s", speaker_name, text)
                publish_live_transcript(
                    meeting_id=meeting_id,
                    speaker_user_id=participant_id,
                    speaker_name=speaker_name,
                    start_ms=buffer_info["start_ms"],
                    end_ms=buffer_info["end_ms"],
                    text=text,
                    is_final=is_end or (duration_sec >= MAX_BUFFER_SECONDS),
                )
        except Exception as stt_err:
            logger.error("STT Transcribe Error: %s", stt_err)

    # Reset buffer sau khi xử lý thành công
    buffer_info["samples"] = []
    buffer_info["start_ms"] = end_ms

    # Cập nhật last_processed_sequence trong Redis Metadata
    meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
    r.hset(meta_key, "last_processed_sequence", str(sequence))

    # Acknowledge TẤT CẢ chunk đã gom vào buffer (không chỉ chunk hiện tại) —
    # nếu không, ~50% chunk nằm pending mãi và worker crash sẽ không replay được
    # (XREADGROUP ">" chỉ giao chunk chưa từng được giao).
    pending_ids = buffer_info.get("msg_ids", [])
    if pending_ids:
        r.xack(stream_key, CONSUMER_GROUP_NAME, *pending_ids)
        buffer_info["msg_ids"] = []

    if is_end:
        audio_buffers.pop(stream_key, None)
        logger.info("Da nhan marker END va hoan tat stream %s", stream_key)


def run_worker():
    """Vòng lặp chính của worker liên tục đọc stream từ Redis."""
    logger.info("Khoi dong Streaming STT Worker %s...", WORKER_ID)
    r = get_redis()
    db = SessionLocal()

    # Stage 12 (PLAN A): Warm STT engine ngay khi worker khởi động — Modal GPU nếu
    # STT_BACKEND=modal (gọi 1 lần transcribe để container warm), ngược lại nạp model
    # local. Chạy thread nền để không block vòng lặp đọc stream.
    def _warm_engine() -> None:
        try:
            from src.config import get_settings

            settings = get_settings()
            if settings.stt_backend == "modal":
                # Gửi 0.5s câm — Modal nạp model GPU + giữ container warm
                silence = np.zeros(int(SAMPLE_RATE * 0.5), dtype=np.float32)
                text = _transcribe_modal(silence)
                logger.info("STT engine (Modal GPU) da warm, text=%r", text)
            else:
                from src.services.transcription import get_whisper_model

                model = get_whisper_model()
                logger.info(
                    "STT engine (local) da warm: device=%s model_size=%s",
                    getattr(model, "device", "unknown"),
                    getattr(model, "model_size", "unknown"),
                )
        except Exception as exc:  # Warm lỗi vẫn để worker chạy — chunk đầu sẽ chậm
            logger.warning("Warm STT engine that bai (worker van chay): %s", exc)

    threading.Thread(target=_warm_engine, name="stt-engine-warm", daemon=True).start()

    try:
        while True:
            # Quét tất cả stream key active
            keys = r.keys("meeting:*:participant:*:audio")
            if not keys:
                time.sleep(0.5)
                continue

            for key in keys:
                stream_key = key.decode("utf-8") if isinstance(key, bytes) else key
                # Tạo consumer group nếu chưa có
                try:
                    r.xgroup_create(stream_key, CONSUMER_GROUP_NAME, id="0", mkstream=True)
                except Exception:
                    pass

                # Đọc batch 10 tin nhắn mới từ stream
                messages = r.xreadgroup(
                    groupname=CONSUMER_GROUP_NAME,
                    consumername=WORKER_ID,
                    streams={stream_key: ">"},
                    count=10,
                    block=100,
                )

                if not messages:
                    continue

                for s_key, chunk_list in messages:
                    for msg_id, data in chunk_list:
                        msg_id_str = msg_id.decode() if isinstance(msg_id, bytes) else msg_id
                        process_stream_chunk(r, db, stream_key, msg_id_str, data)

            time.sleep(0.1)
    except KeyboardInterrupt:
        logger.info("Dung Worker theo yeu cau nguoi dung.")
    finally:
        db.close()


if __name__ == "__main__":
    run_worker()
