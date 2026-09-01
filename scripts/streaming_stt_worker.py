""" Tiến trình Worker xử lý Redis Stream STT thời gian thực (Streaming STT Worker).

Chạy worker:
    python scripts/streaming_stt_worker.py

Chức năng:
    - Quét và đọc các audio chunk PCM 16kHz từ Redis Streams (meeting:*:participant:*:audio)
    - Tách transport chunk khỏi utterance bằng VAD + khoảng lặng
    - Trích xuất giọng nói qua PhoWhisper STT (Modal GPU / Local engine)
    - Đẩy kết quả Live Transcript về Redis Pub/Sub và lưu vết sequence
"""

from __future__ import annotations

import base64
import json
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
from src.services.live_asr import (
    LiveASRProvider,
    create_live_asr_provider,
    is_obvious_streaming_garbage,
)
from src.services.meeting_stream_service import (
    CONSUMER_GROUP_NAME,
    publish_live_transcript,
)
from src.services.streaming_asr_config import load_streaming_asr_config
from src.services.streaming_asr_quality import (
    ASRResult,
    coerce_asr_result,
    evaluate_asr_quality,
)
from src.services.streaming_vad import detect_streaming_speech

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("streaming_stt_worker")

WORKER_ID = f"worker-{os.getpid()}"
SAMPLE_RATE = 16000
ASR_CONFIG = load_streaming_asr_config()
# Backward-compatible read-only aliases for benchmark logs and older focused tests.
MIN_PARTIAL_SPEECH_CONTEXT_SECONDS = ASR_CONFIG.partial.min_context_ms / 1000.0
PARTIAL_INTERVAL_SECONDS = ASR_CONFIG.partial.update_interval_ms / 1000.0
MAX_PARTIAL_CONTEXT_SECONDS = ASR_CONFIG.partial.max_context_ms / 1000.0
MAX_UTTERANCE_SECONDS = ASR_CONFIG.emergency_max_utterance_ms / 1000.0
END_SILENCE_MS = ASR_CONFIG.vad.end_of_speech_silence_ms
LATENCY_DEBUG = os.getenv("STREAMING_LATENCY_DEBUG", "").lower() == "true"
TRACE_DEBUG = os.getenv("STREAMING_STT_TRACE_DEBUG", "").lower() == "true"
WORKER_LEADER_LOCK_KEY = "meeting:streaming_stt:active_consumer"
WORKER_LEADER_LOCK_TTL_SECONDS = 30

# In-memory buffer lưu trữ PCM tạm cho từng stream key: stream_key -> list of pcm samples
audio_buffers: dict[str, dict] = {}
zipformer_buffers: dict[str, dict] = {}
live_asr_provider: LiveASRProvider | None = None
live_asr_startup_error: str | None = None


def _trace_event(stage: str, **fields) -> None:
    """Ghi metadata chẩn đoán STT, tuyệt đối không ghi raw audio/base64."""
    if not TRACE_DEBUG:
        return
    logger.info(
        "stream_stt_trace=%s",
        json.dumps({"stage": stage, **fields}, ensure_ascii=False, default=str),
    )


def acquire_active_consumer_lease(r, *, blocking: bool = False):
    """Giành quyền SỞ HỮU DUY NHẤT decoder state; trả None nếu worker khác đang giữ.

    Decoder state nằm trong RAM tiến trình. Hai worker cùng đọc một consumer group thì audio
    của CÙNG một câu nói bị chia cho hai decoder độc lập — ra hai utterance_id, transcript
    nhân đôi và lệch thứ tự.

    Dùng `redis.lock` chứ KHÔNG phải `SET key worker_id`: redis-py cấp token ngẫu nhiên cho
    mỗi chủ sở hữu và chạy Lua để `extend`/`release` chỉ thành công khi token còn khớp. Nhờ
    đó worker B không xoá được lease mà A vừa gia hạn, còn worker chết thì lease tự hết hạn
    sau TTL và người khác nhận được (không mất TTL = một lần crash là kẹt vĩnh viễn).
    """
    lock = r.lock(
        WORKER_LEADER_LOCK_KEY,
        timeout=WORKER_LEADER_LOCK_TTL_SECONDS,
        thread_local=False,
    )
    return lock if lock.acquire(blocking=blocking) else None


def _deterministic_utterance_id(
    meeting_id: uuid.UUID,
    participant_id: uuid.UUID,
    stream_session_id: str,
    speech_sequence: int,
) -> str:
    """ID ổn định qua retry/replay của CÙNG một lượt nói thật.

    Không lấy từ nội dung transcript (hai lượt nói có thể trùng chữ) và không lấy từ thời
    điểm ASR trả kết quả (mỗi lần retry lại khác). Bốn chiều danh tính dưới đây đủ tách
    cuộc họp / người nói / phiên capture / lượt nói.
    """
    return str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"vinavoice:{meeting_id}:{participant_id}:{stream_session_id}:{speech_sequence}",
    ))


def _message_drop_reason(
    r,
    meeting_id: uuid.UUID,
    participant_id: uuid.UUID,
    stream_session_id: str,
    sequence: int,
    *,
    is_end: bool,
) -> str | None:
    """Loại gói cũ/replay TRƯỚC khi chạm decoder, thay vì sửa hậu quả sau đó."""
    meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
    meta = r.hgetall(meta_key)
    if not meta:
        return None
    current_session = meta.get(b"stream_session_id", b"").decode()
    if current_session and stream_session_id != current_session:
        return "stale_stream_session"
    if is_end:
        # CHỈ chặn khi CHÍNH marker END của phiên này đã được xử lý xong.
        #
        # KHÔNG được bám vào "đã có utterance nào finalize chưa": nói câu 1, im 1.2s (VAD
        # chốt câu 1), nói câu 2 rồi bấm kết thúc -> marker END bị coi là thừa và bị bỏ,
        # câu 2 nằm mãi ở trạng thái OPEN. Câu cuối trước khi kết thúc họp biến mất.
        consumed_end = meta.get(b"end_consumed_session", b"").decode()
        return "end_marker_already_consumed" if consumed_end == stream_session_id else None
    last_processed = int(meta.get(b"last_processed_sequence", -1))
    if stream_session_id and stream_session_id == current_session and sequence <= last_processed:
        return "audio_sequence_already_processed"
    return None


def _next_utterance_sequence(r, meeting_id: uuid.UUID, participant_id: uuid.UUID) -> int:
    meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
    return int(r.hincrby(meta_key, "utterance_counter", 1))


def _publish_utterance_event(r, state: dict, *, final: bool = False, **fields):
    """Publish kèm revision tăng dần và ghi lại trạng thái utterance đang mở."""
    state["revision"] = int(state.get("revision") or 0) + 1
    item = publish_live_transcript(
        **fields,
        revision=state["revision"],
        speech_started_at_ms=state.get("speech_started_at_epoch_ms")
        or state.get("utterance_started_at_ms"),
    )
    meeting_id = fields["meeting_id"]
    participant_id = fields["speaker_user_id"]
    meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
    r.hset(meta_key, mapping={
        "active_utterance_id": state.get("utterance_id") or "",
        "active_utterance_session": state.get("stream_session_id") or "",
        "active_utterance_sequence": state.get("utterance_sequence") or 0,
        "active_utterance_revision": state["revision"],
        "active_utterance_status": "FINALIZED" if final else "OPEN",
    })
    return item


def _resolve_speaker_name(db, participant_id: uuid.UUID) -> str:
    """Tên hiển thị của người đang nói. Họp online mỗi người một track nên biết CHẮC là ai.

    Ba sửa so với bản trước, mỗi cái vá một cách rơi về "Participant" một cách âm thầm:

    1. `user.full_name` RỖNG vẫn là falsy nhưng bản cũ trả thẳng nó — ra chuỗi rỗng, hiển
       thị y như không có tên. Giờ lùi về phần trước @ của email.
    2. `except Exception` nuốt sạch lỗi. Đo trên production: cùng một participant_id, tra
       tay ra 'neti' nhưng bản ghi thật lại là 'Participant' — tức có lỗi bị nuốt mà không
       ai biết. Giờ ghi log cảnh báo.
    3. Phiên DB hỏng từ vòng lặp trước thì mọi truy vấn sau đều lỗi; `db.rollback()` cho nó
       một cơ hội trước khi bỏ cuộc.
    """
    try:
        user = db.query(User).filter(User.id == participant_id).first()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Tra ten nguoi noi that bai (%s), thu rollback: %s", participant_id, exc)
        try:
            db.rollback()
            user = db.query(User).filter(User.id == participant_id).first()
        except Exception as exc2:  # noqa: BLE001
            logger.warning("Van khong tra duoc ten nguoi noi (%s): %s", participant_id, exc2)
            return "Participant"

    if user is None:
        logger.warning("Khong tim thay user cho participant_id=%s", participant_id)
        return "Participant"
    return (user.full_name or "").strip() or (user.email or "").split("@")[0] or "Participant"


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


def _transcribe_modal(pcm_float32: np.ndarray) -> ASRResult:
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
        beam_size=ASR_CONFIG.decoder.beam_size,
        hotwords=ASR_CONFIG.decoder.hotwords,
        language=ASR_CONFIG.decoder.language,
        streaming_profile=True,
        task=ASR_CONFIG.decoder.task,
        temperature=ASR_CONFIG.decoder.temperature,
        condition_on_previous_text=ASR_CONFIG.decoder.condition_on_previous_text,
        no_speech_threshold=ASR_CONFIG.decoder.no_speech_threshold,
        log_prob_threshold=ASR_CONFIG.decoder.log_prob_threshold,
        compression_ratio_threshold=(
            ASR_CONFIG.decoder.compression_ratio_threshold
        ),
        repetition_penalty=ASR_CONFIG.decoder.repetition_penalty,
        no_repeat_ngram_size=ASR_CONFIG.decoder.no_repeat_ngram_size,
    ):
        if buoc.get("loai") == "ket_qua":
            kq = buoc
    if kq is None:
        raise RuntimeError("Modal khong tra ve ket qua")
    result = coerce_asr_result(kq)
    _trace_event(
        "MODAL_RESULT",
        input_sample_count=len(pcm_float32),
        input_duration_seconds=round(len(pcm_float32) / SAMPLE_RATE, 3),
        wav_byte_count=len(wav_bytes),
        modal_audio_duration_seconds=kq.get("audio_duration_s"),
        model=kq.get("model"),
        language=kq.get("language", "vi"),
        beam_size=ASR_CONFIG.decoder.beam_size,
        phowhisper_raw_output=kq.get("text", result.text),
        joined_word_output=result.text,
        decoder_quality=kq.get("quality"),
    )
    return result


def _warm_modal() -> dict:
    """Warm/load the Modal class without running PhoWhisper on synthetic silence."""
    import modal
    from src.config import get_settings

    settings = get_settings()
    cls = modal.Cls.from_name(
        settings.modal_app_name,
        settings.modal_class_name,
        environment_name=settings.modal_environment,
    )
    return cls().warm.remote()


def transcribe_window(pcm_float32: np.ndarray, time_offset: float) -> ASRResult:
    """Stage 4: STT window audio — ưu tiên PhoWhisper trên **Modal GPU** khi
    `STT_BACKEND=modal` (đúng PLAN), tự fallback engine local nếu Modal lỗi."""
    from src.config import get_settings

    settings = get_settings()
    if settings.stt_backend == "modal":
        try:
            # Kết quả rỗng là một kết quả hợp lệ (không nhận ra lời nói), không
            # phải lỗi hạ tầng và tuyệt đối không được kích hoạt fallback local.
            return coerce_asr_result(_transcribe_modal(pcm_float32))
        except Exception as exc:
            logger.warning("Modal STT loi (%s) — fallback engine local", exc)

    from src.services.transcription import transcribe_array

    stt_result = transcribe_array(pcm_float32, time_offset=time_offset)
    if hasattr(stt_result, "text"):
        return ASRResult(stt_result.text.strip())
    if isinstance(stt_result, dict):
        return coerce_asr_result(stt_result)
    return ASRResult(str(stt_result).strip())


def detect_speech_and_silence(samples: np.ndarray, **_kwargs) -> dict:
    """Compatibility seam backed by the configured authoritative VAD engine."""
    evidence = detect_streaming_speech(
        samples,
        sample_rate=SAMPLE_RATE,
        config=ASR_CONFIG.vad,
    )
    return {
        "engine": evidence.engine,
        "pure_silence": evidence.pure_silence,
        "is_speech": evidence.is_speech,
        "rms_db": evidence.rms_db,
        "speech_ratio": evidence.speech_ratio,
        "speech_duration_ms": evidence.speech_duration_ms,
        "leading_silence_ms": evidence.leading_silence_ms,
        "trailing_silence_ms": evidence.trailing_silence_ms,
    }


def _ack_zipformer_chunk(r, stream_key: str, meeting_id: uuid.UUID,
                         participant_id: uuid.UUID, message_id: str, sequence: int) -> None:
    meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
    r.hset(meta_key, mapping={"last_processed_sequence": str(sequence)})
    r.xack(stream_key, CONSUMER_GROUP_NAME, message_id)


def _process_zipformer_chunk(
    r,
    db,
    stream_key: str,
    message_id: str,
    data: dict,
    *,
    meeting_id: uuid.UUID,
    participant_id: uuid.UUID,
) -> None:
    """Stateful CPU Live ASR. This path never writes canonical TranscriptSegments."""
    sequence = int(data.get(b"sequence", b"0").decode())
    start_ms = int(data.get(b"start_ms", b"0").decode())
    end_ms = int(data.get(b"end_ms", b"0").decode())
    is_end = data.get(b"is_end", b"0").decode() == "1"
    pcm_base64_str = data.get(b"pcm_base64", b"").decode()
    incoming_session = data.get(b"stream_session_id", b"").decode()
    now_epoch_ms = int(time.time() * 1000)

    drop_reason = _message_drop_reason(
        r, meeting_id, participant_id, incoming_session, sequence, is_end=is_end
    )
    if drop_reason:
        # Đây là nơi bảo vệ chính khỏi gói trễ liên-phiên: nếu không chặn ở đây, khối
        # "session đổi" bên dưới sẽ hiểu nhầm gói cũ là một phiên MỚI hợp lệ, reset
        # decoder đang chạy và mở một utterance sai.
        _trace_event(
            "DROP_STALE_SESSION" if drop_reason == "stale_stream_session" else "DROP_DUPLICATE",
            meeting_id=meeting_id,
            participant_id=participant_id,
            stream_session_id=incoming_session,
            sequence=sequence,
            event_type=drop_reason,
        )
        _ack_zipformer_chunk(r, stream_key, meeting_id, participant_id, message_id, sequence)
        return

    state = zipformer_buffers.get(stream_key)
    if state and incoming_session and state["stream_session_id"] != incoming_session:
        if live_asr_provider is not None:
            live_asr_provider.reset(state["decoder_id"])
        zipformer_buffers.pop(stream_key, None)
        state = None

    if state is None:
        session = incoming_session or f"unknown-{participant_id}"
        state = {
            "stream_session_id": session,
            "decoder_id": f"{stream_key}:{session}",
            "pre_roll": np.empty(0, dtype=np.float32),
            "utterance_id": None,
            "utterance_sequence": None,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "speech_started_at_epoch_ms": None,
            "trailing_silence_ms": 0,
            "last_text": "",
            "last_publish_at": 0.0,
            "first_audio_at": None,
            "first_partial_ms": None,
            "speaker_name": None,
            "audio_seconds": 0.0,
            "revision": 0,
        }
        zipformer_buffers[stream_key] = state

    if live_asr_provider is None:
        # Provider startup failures degrade captions only. Recording/End Meeting use
        # separate services and continue normally.
        publish_live_transcript(
            meeting_id=meeting_id,
            speaker_user_id=participant_id,
            speaker_name=state["speaker_name"] or _resolve_speaker_name(db, participant_id),
            start_ms=start_ms,
            end_ms=end_ms,
            text="Phụ đề trực tiếp tạm thời không khả dụng",
            is_final=False,
            utterance_id=f"live-asr-unavailable:{state['stream_session_id']}",
            display_state="unavailable",
            stability={"reason": live_asr_startup_error or "provider_unavailable"},
            stream_session_id=state["stream_session_id"],
            utterance_sequence=sequence,
            utterance_started_at_ms=now_epoch_ms,
        )
        _ack_zipformer_chunk(r, stream_key, meeting_id, participant_id, message_id, sequence)
        return

    samples = pcm_base64_to_float32(pcm_base64_str) if pcm_base64_str else np.empty(0, np.float32)
    vad = detect_speech_and_silence(samples) if len(samples) else None
    chunk_ms = round(len(samples) * 1000 / SAMPLE_RATE) if len(samples) else 0

    if state["utterance_id"] is None and vad and not vad["is_speech"]:
        pad_samples = int(ASR_CONFIG.vad.speech_pad_ms * SAMPLE_RATE / 1000)
        state["pre_roll"] = samples[-pad_samples:] if pad_samples else np.empty(0, np.float32)
        if not is_end:
            _ack_zipformer_chunk(r, stream_key, meeting_id, participant_id, message_id, sequence)
            return

    try:
        if state["utterance_id"] is None and vad and vad["is_speech"]:
            state["utterance_id"] = _deterministic_utterance_id(
                meeting_id, participant_id, state["stream_session_id"], sequence
            )
            state["utterance_sequence"] = _next_utterance_sequence(
                r, meeting_id, participant_id
            )
            state["start_ms"] = start_ms + int(vad.get("leading_silence_ms", 0))
            state["end_ms"] = end_ms
            capture_raw = data.get(b"capture_started_at_ms", b"").decode()
            capture_epoch_ms = int(capture_raw) if capture_raw else now_epoch_ms - chunk_ms
            state["speech_started_at_epoch_ms"] = (
                capture_epoch_ms + int(vad.get("leading_silence_ms", 0))
            )
            state["speaker_name"] = _resolve_speaker_name(db, participant_id)
            state["first_audio_at"] = time.monotonic()
            live_asr_provider.create_stream(state["decoder_id"])
            _publish_utterance_event(
                r,
                state,
                meeting_id=meeting_id,
                speaker_user_id=participant_id,
                speaker_name=state["speaker_name"],
                start_ms=state["start_ms"],
                end_ms=end_ms,
                text="",
                is_final=False,
                utterance_id=state["utterance_id"],
                display_state="recognizing",
                stability={"reason": "zipformer_decoding", "provider": "zipformer"},
                stream_session_id=state["stream_session_id"],
                utterance_sequence=state["utterance_sequence"],
                utterance_started_at_ms=state["speech_started_at_epoch_ms"],
            )
            if len(state["pre_roll"]):
                live_asr_provider.accept_audio(state["decoder_id"], state["pre_roll"])
            state["pre_roll"] = np.empty(0, np.float32)

        update = None
        if state["utterance_id"] is not None and len(samples):
            update = live_asr_provider.accept_audio(state["decoder_id"], samples)
            state["audio_seconds"] = update.audio_seconds
            state["end_ms"] = end_ms
            if vad and vad["is_speech"]:
                state["trailing_silence_ms"] = int(vad["trailing_silence_ms"])
            else:
                state["trailing_silence_ms"] += chunk_ms

        final_boundary = bool(
            state["utterance_id"]
            and (
                is_end
                or state["trailing_silence_ms"] >= END_SILENCE_MS
                or state["audio_seconds"] >= float(os.getenv("LIVE_ASR_SAFETY_MAX_SECONDS", "120"))
            )
        )
        if state["utterance_id"] and not final_boundary and update:
            changed = update.text and update.text != state["last_text"]
            publish_due = time.monotonic() - state["last_publish_at"] >= (
                int(os.getenv("LIVE_PARTIAL_PUBLISH_MS", "400")) / 1000.0
            )
            if changed and publish_due and not is_obvious_streaming_garbage(update.text):
                elapsed_ms = round((time.monotonic() - state["first_audio_at"]) * 1000)
                if state["first_partial_ms"] is None:
                    state["first_partial_ms"] = elapsed_ms
                _publish_utterance_event(
                    r,
                    state,
                    meeting_id=meeting_id,
                    speaker_user_id=participant_id,
                    speaker_name=state["speaker_name"],
                    start_ms=state["start_ms"],
                    end_ms=state["end_ms"],
                    text=update.text,
                    is_final=False,
                    utterance_id=state["utterance_id"],
                    display_state="stable_partial",
                    stability={
                        "reason": "zipformer_text_changed",
                        "provider": "zipformer",
                        "decode_ms": round(update.decode_ms, 2),
                        "rtf": round(update.rtf, 4),
                    },
                    stream_session_id=state["stream_session_id"],
                    utterance_sequence=state["utterance_sequence"],
                    utterance_started_at_ms=state["speech_started_at_epoch_ms"],
                )
                state["last_text"] = update.text
                state["last_publish_at"] = time.monotonic()

        if final_boundary:
            finalized = live_asr_provider.finalize(state["decoder_id"])
            final_text = finalized.text if not is_obvious_streaming_garbage(finalized.text) else ""
            final_ms = round((time.monotonic() - state["first_audio_at"]) * 1000)
            _publish_utterance_event(
                r,
                state,
                final=True,
                meeting_id=meeting_id,
                speaker_user_id=participant_id,
                speaker_name=state["speaker_name"],
                start_ms=state["start_ms"],
                end_ms=state["end_ms"],
                text=final_text,
                is_final=bool(final_text),
                utterance_id=state["utterance_id"],
                display_state="final" if final_text else "idle",
                stability={
                    "reason": "zipformer_endpoint" if final_text else "zipformer_empty",
                    "provider": "zipformer",
                    "first_partial_ms": state["first_partial_ms"],
                    "final_ms": final_ms,
                    "decode_ms": round(finalized.decode_ms, 2),
                    "rtf": round(finalized.rtf, 4),
                },
                stream_session_id=state["stream_session_id"],
                utterance_sequence=state["utterance_sequence"],
                utterance_started_at_ms=state["speech_started_at_epoch_ms"],
            )
            logger.info(
                "live_asr meeting=%s participant=%s session=%s utterance=%s "
                "provider=zipformer first_partial_ms=%s final_ms=%s rtf=%.4f",
                meeting_id, participant_id, state["stream_session_id"],
                state["utterance_id"], state["first_partial_ms"], final_ms,
                finalized.rtf,
            )
            zipformer_buffers.pop(stream_key, None)
    except Exception as exc:
        logger.exception(
            "live_asr_failure meeting=%s participant=%s session=%s: %s",
            meeting_id, participant_id, state["stream_session_id"], exc,
        )
        live_asr_provider.reset(state["decoder_id"])
        if state["utterance_id"]:
            _publish_utterance_event(
                r,
                state,
                final=True,
                meeting_id=meeting_id,
                speaker_user_id=participant_id,
                speaker_name=state["speaker_name"] or "Người nói",
                start_ms=state["start_ms"],
                end_ms=state["end_ms"],
                text="Phụ đề trực tiếp tạm thời không khả dụng",
                is_final=False,
                utterance_id=state["utterance_id"],
                display_state="unavailable",
                stability={"reason": "zipformer_failure", "provider": "zipformer"},
                stream_session_id=state["stream_session_id"],
                utterance_sequence=state["utterance_sequence"],
                utterance_started_at_ms=state["speech_started_at_epoch_ms"],
            )
        zipformer_buffers.pop(stream_key, None)
    finally:
        if is_end and state.get("stream_session_id"):
            # Đánh dấu SAU khi đã xử lý xong: một END bị Redis giao lại lần hai (crash/
            # restart worker, XREADGROUP at-least-once) trở thành no-op ở lần sau, nhưng
            # utterance đang mở vẫn kịp finalize ở lần xử lý đầu tiên.
            meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
            r.hset(meta_key, mapping={"end_consumed_session": state["stream_session_id"]})
        _ack_zipformer_chunk(r, stream_key, meeting_id, participant_id, message_id, sequence)


def process_stream_chunk(
    r,
    db,
    stream_key: str,
    message_id: str,
    data: dict,
):
    """Xử lý từng chunk tin nhắn đọc từ Redis Stream."""
    t5_worker_received_ms = int(time.time() * 1000)
    try:
        meeting_id_str = stream_key.split(":")[1]
        participant_id_str = stream_key.split(":")[3]
        meeting_id = uuid.UUID(meeting_id_str)
        participant_id = uuid.UUID(participant_id_str)
    except Exception as e:
        logger.error("Lỗi parse stream key %s: %s", stream_key, e)
        return

    if os.getenv("LIVE_ASR_PROVIDER", "zipformer").strip().casefold() == "zipformer":
        _process_zipformer_chunk(
            r,
            db,
            stream_key,
            message_id,
            data,
            meeting_id=meeting_id,
            participant_id=participant_id,
        )
        return

    chunk_started_at = time.perf_counter()
    is_end = data.get(b"is_end", b"0").decode() == "1"
    pcm_base64_str = data.get(b"pcm_base64", b"").decode()
    sequence = int(data.get(b"sequence", b"0").decode())
    start_ms = int(data.get(b"start_ms", b"0").decode())
    end_ms = int(data.get(b"end_ms", b"0").decode())
    client_sent_raw = data.get(b"client_sent_at_ms", b"").decode()
    stream_session_id = data.get(b"stream_session_id", b"").decode()
    drop_reason = _message_drop_reason(
        r, meeting_id, participant_id, stream_session_id, sequence, is_end=is_end
    )
    if drop_reason:
        _trace_event(
            "DROP_STALE_SESSION" if drop_reason == "stale_stream_session" else "DROP_DUPLICATE",
            meeting_id=meeting_id,
            participant_id=participant_id,
            stream_session_id=stream_session_id,
            sequence=sequence,
            event_type=drop_reason,
        )
        r.xack(stream_key, CONSUMER_GROUP_NAME, message_id)
        return

    def _optional_ms(field: bytes):
        raw = data.get(field, b"").decode()
        return int(raw) if raw else None

    chunk_timing = {
        "stream_session_id": stream_session_id,
        "sequence": sequence,
        "t0_capture_started_ms": _optional_ms(b"capture_started_at_ms"),
        "t1_chunk_ready_ms": _optional_ms(b"chunk_ready_at_ms"),
        "t2_client_send_ms": int(client_sent_raw) if client_sent_raw else None,
        "t3_api_received_ms": _optional_ms(b"api_received_at_ms"),
        "t4_redis_enqueued_ms": _optional_ms(b"redis_enqueued_at_ms"),
        "t5_worker_received_ms": t5_worker_received_ms,
    }
    client_to_worker_ms = (
        max(0, int(time.time() * 1000) - int(client_sent_raw))
        if client_sent_raw
        else None
    )

    existing_buffer = audio_buffers.get(stream_key)
    if (
        existing_buffer
        and existing_buffer.get("stream_session_id")
        and existing_buffer["stream_session_id"] != stream_session_id
    ):
        audio_buffers.pop(stream_key, None)
    buffer_info = audio_buffers.setdefault(stream_key, {
        "samples": [],
        "pre_roll": np.empty(0, dtype=np.float32),
        "post_pad_added": False,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "last_seq": sequence,
        "msg_ids": [],
        "utterance_id": None,
        "utterance_sequence": None,
        "utterance_started_at_ms": None,
        "stream_session_id": None,
        "last_text": "",
        "previous_hypothesis": "",
        "stable_partial_text": "",
        "suppressed_partials": 0,
        "last_inference_samples": 0,
        "last_inference_at": 0.0,
        "trailing_silence_ms": 0,
        "speech_duration_ms": 0,
        "inference_count": 0,
        "total_inference_audio_seconds": 0.0,
        "last_vad": {},
        "speaker_name": None,
        "last_timing": {},
        "revision": 0,
    })
    if message_id in buffer_info["msg_ids"]:
        _trace_event(
            "DROP_DUPLICATE",
            meeting_id=meeting_id,
            participant_id=participant_id,
            stream_session_id=stream_session_id,
            sequence=sequence,
            event_type="redis_message_already_buffered",
        )
        return
    buffer_info["msg_ids"].append(message_id)

    samples = np.empty(0, dtype=np.float32)
    vad = None
    if pcm_base64_str:
        samples = pcm_base64_to_float32(pcm_base64_str)
        buffer_info["end_ms"] = end_ms
        buffer_info["last_seq"] = sequence
        t6_vad_started_ms = int(time.time() * 1000)
        vad_started_at = time.perf_counter()
        vad = detect_speech_and_silence(
            samples,
            sample_rate=SAMPLE_RATE,
        )
        vad_ms = (time.perf_counter() - vad_started_at) * 1000
        t7_vad_ended_ms = int(time.time() * 1000)
        chunk_timing.update({
            "t6_vad_started_ms": t6_vad_started_ms,
            "t7_vad_ended_ms": t7_vad_ended_ms,
        })
        buffer_info["last_timing"] = chunk_timing
        buffer_info["last_vad"] = dict(vad)
        chunk_ms = max(1, int(len(samples) / SAMPLE_RATE * 1000))

        if vad["pure_silence"]:
            # Silence là tín hiệu boundary, không bao giờ đưa vào PhoWhisper.
            if buffer_info["utterance_id"]:
                buffer_info["trailing_silence_ms"] += chunk_ms
                if not buffer_info["post_pad_added"] and ASR_CONFIG.vad.speech_pad_ms:
                    pad_samples = int(ASR_CONFIG.vad.speech_pad_ms * SAMPLE_RATE / 1000)
                    buffer_info["samples"].append(samples[:pad_samples])
                    buffer_info["post_pad_added"] = True
            elif ASR_CONFIG.vad.speech_pad_ms:
                pad_samples = int(ASR_CONFIG.vad.speech_pad_ms * SAMPLE_RATE / 1000)
                buffer_info["pre_roll"] = samples[-pad_samples:]
        else:
            if not buffer_info["utterance_id"]:
                buffer_info["utterance_id"] = _deterministic_utterance_id(
                    meeting_id, participant_id, stream_session_id, sequence
                )
                buffer_info["start_ms"] = start_ms
                buffer_info["utterance_sequence"] = _next_utterance_sequence(
                    r, meeting_id, participant_id
                )
                buffer_info["stream_session_id"] = stream_session_id
                capture_started_at_ms = chunk_timing.get("t0_capture_started_ms")
                if capture_started_at_ms is None:
                    chunk_duration_ms = max(0, end_ms - start_ms)
                    capture_started_at_ms = (
                        int(client_sent_raw) - chunk_duration_ms
                        if client_sent_raw
                        else t5_worker_received_ms - chunk_duration_ms
                    )
                buffer_info["utterance_started_at_ms"] = capture_started_at_ms
                if not buffer_info["speaker_name"]:
                    buffer_info["speaker_name"] = _resolve_speaker_name(
                        db, participant_id
                    )
                _publish_utterance_event(
                    r,
                    buffer_info,
                    meeting_id=meeting_id,
                    speaker_user_id=participant_id,
                    speaker_name=buffer_info["speaker_name"],
                    start_ms=buffer_info["start_ms"],
                    end_ms=buffer_info["end_ms"],
                    text="",
                    is_final=False,
                    utterance_id=buffer_info["utterance_id"],
                    timing=chunk_timing if LATENCY_DEBUG else None,
                    display_state="recognizing",
                    stability={"reason": "awaiting_hypothesis"},
                    stream_session_id=buffer_info["stream_session_id"],
                    utterance_sequence=buffer_info["utterance_sequence"],
                    utterance_started_at_ms=buffer_info["utterance_started_at_ms"],
                )
                if len(buffer_info["pre_roll"]):
                    buffer_info["samples"].append(buffer_info["pre_roll"])
                buffer_info["pre_roll"] = np.empty(0, dtype=np.float32)
            buffer_info["samples"].append(samples)
            buffer_info["speech_duration_ms"] += int(vad["speech_duration_ms"])
            buffer_info["trailing_silence_ms"] = int(vad["trailing_silence_ms"])
            buffer_info["post_pad_added"] = False
        transport_duration_seconds = max(0, end_ms - start_ms) / 1000.0
        _trace_event(
            "VAD_CHUNK",
            meeting_id=meeting_id,
            participant_id=participant_id,
            stream_session_id=stream_session_id,
            utterance_id=buffer_info["utterance_id"],
            sequence=sequence,
            sample_count=len(samples),
            decoded_duration_seconds=round(len(samples) / SAMPLE_RATE, 3),
            transport_duration_seconds=round(transport_duration_seconds, 3),
            derived_sample_rate_hz=(
                round(len(samples) / transport_duration_seconds, 1)
                if transport_duration_seconds > 0
                else None
            ),
            rms_db=round(float(vad["rms_db"]), 2),
            speech_ratio=round(float(vad["speech_ratio"]), 3),
            speech_duration_ms=int(vad["speech_duration_ms"]),
            trailing_silence_ms=int(vad["trailing_silence_ms"]),
            pure_silence=bool(vad["pure_silence"]),
            vad_engine=vad.get("engine", ASR_CONFIG.vad.engine),
            vad_classification=("silence" if vad["pure_silence"] else "speech"),
        )
        logger.info(
            "stream_stage=vad meeting=%s user=%s seq=%d rms_db=%.1f speech_ratio=%.2f "
            "pure_silence=%s trailing_silence_ms=%d vad_ms=%.1f client_to_worker_ms=%s",
            meeting_id, participant_id, sequence, vad["rms_db"], vad["speech_ratio"],
            vad["pure_silence"], buffer_info["trailing_silence_ms"], vad_ms,
            client_to_worker_ms,
        )

    total_samples = sum(len(s) for s in buffer_info["samples"])
    duration_sec = total_samples / SAMPLE_RATE
    speech_context_sec = buffer_info["speech_duration_ms"] / 1000.0
    silence_final = bool(
        buffer_info["utterance_id"]
        and buffer_info["trailing_silence_ms"] >= END_SILENCE_MS
    )
    max_final = bool(
        MAX_UTTERANCE_SECONDS > 0 and duration_sec >= MAX_UTTERANCE_SECONDS
    )
    should_infer = bool(
        total_samples
        and (
            is_end
            or silence_final
            or max_final
            or (
                speech_context_sec >= MIN_PARTIAL_SPEECH_CONTEXT_SECONDS
                and total_samples - buffer_info["last_inference_samples"]
                >= int(PARTIAL_INTERVAL_SECONDS * SAMPLE_RATE)
                and (
                    not buffer_info["last_inference_at"]
                    or time.monotonic() - buffer_info["last_inference_at"]
                    >= PARTIAL_INTERVAL_SECONDS
                )
            )
        )
    )
    is_final = bool(is_end or silence_final or max_final)
    result = ASRResult("")
    final_event_published = False

    if should_infer:
        full_audio = np.concatenate(buffer_info["samples"])
        max_partial_samples = max(1, int(MAX_PARTIAL_CONTEXT_SECONDS * SAMPLE_RATE))
        inference_audio = (
            full_audio if is_final else full_audio[-max_partial_samples:]
        )
        inference_offset_seconds = max(
            0.0, (len(full_audio) - len(inference_audio)) / SAMPLE_RATE
        )
        logger.info(
            "stream_stage=stt_start meeting=%s user=%s utterance=%s duration=%.2fs "
            "input=%.2fs speech=%.2fs seq=%d final=%s",
            meeting_id,
            participant_id,
            buffer_info["utterance_id"],
            duration_sec,
            len(inference_audio) / SAMPLE_RATE,
            speech_context_sec,
            sequence,
            is_final,
        )

        try:
            if not buffer_info["speaker_name"]:
                buffer_info["speaker_name"] = _resolve_speaker_name(db, participant_id)

            t8_stt_started_ms = int(time.time() * 1000)
            stt_started_at = time.perf_counter()
            result = coerce_asr_result(transcribe_window(
                inference_audio,
                time_offset=(
                    buffer_info["start_ms"] / 1000.0 + inference_offset_seconds
                ),
            ))
            text = result.text
            stt_ms = (time.perf_counter() - stt_started_at) * 1000
            buffer_info["inference_count"] += 1
            buffer_info["total_inference_audio_seconds"] += (
                len(inference_audio) / SAMPLE_RATE
            )
            t9_stt_ended_ms = int(time.time() * 1000)
            inference_timing = {"stt_ms": round(stt_ms, 1)}
            if LATENCY_DEBUG:
                inference_timing.update({
                    **chunk_timing,
                    "t8_stt_started_ms": t8_stt_started_ms,
                    "t9_stt_ended_ms": t9_stt_ended_ms,
                })
            buffer_info["last_timing"] = inference_timing
            buffer_info["last_inference_samples"] = total_samples
            buffer_info["last_inference_at"] = time.monotonic()

            last_vad = buffer_info.get("last_vad") or {}
            _trace_event(
                "STT_INFERENCE",
                meeting_id=meeting_id,
                participant_id=participant_id,
                stream_session_id=stream_session_id,
                utterance_id=buffer_info["utterance_id"],
                sequence=sequence,
                inference_number=buffer_info["inference_count"],
                audio_duration_seconds=round(duration_sec, 3),
                speech_duration_seconds=round(
                    buffer_info["speech_duration_ms"] / 1000.0, 3
                ),
                trailing_silence_ms=buffer_info["trailing_silence_ms"],
                vad_classification=(
                    "silence" if last_vad.get("pure_silence") else "speech"
                ),
                vad_rms_db=last_vad.get("rms_db"),
                vad_speech_ratio=last_vad.get("speech_ratio"),
                is_partial=not is_final,
                is_final=is_final,
                stt_input_window_duration_seconds=round(
                    len(inference_audio) / SAMPLE_RATE, 3
                ),
                modal_calls_per_utterance=buffer_info["inference_count"],
                total_audio_seconds_processed_by_phowhisper=round(
                    buffer_info["total_inference_audio_seconds"], 3
                ),
                stt_ms=round(stt_ms, 1),
                phowhisper_raw_output=text,
                no_speech_prob=result.no_speech_prob,
                avg_logprob=result.avg_logprob,
                compression_ratio=result.compression_ratio,
                min_word_probability=result.min_word_probability,
            )

            previous_hypothesis = buffer_info["previous_hypothesis"]
            if text:
                buffer_info["last_text"] = text
            decision = evaluate_asr_quality(
                result,
                previous_text=previous_hypothesis,
                speech_context_seconds=speech_context_sec,
                speech_ratio=(
                    buffer_info["speech_duration_ms"]
                    / max(1, sum(len(chunk) for chunk in buffer_info["samples"]))
                    * SAMPLE_RATE
                    / 1000.0
                ),
                is_final=is_final,
                config=ASR_CONFIG,
            )
            if is_final:
                final_text = (
                    decision.text
                    if decision.state == "final"
                    else buffer_info["stable_partial_text"]
                )
                _publish_utterance_event(
                    r,
                    buffer_info,
                    final=True,
                    meeting_id=meeting_id,
                    speaker_user_id=participant_id,
                    speaker_name=buffer_info["speaker_name"],
                    start_ms=buffer_info["start_ms"],
                    end_ms=buffer_info["end_ms"],
                    text=final_text,
                    is_final=bool(final_text),
                    utterance_id=buffer_info["utterance_id"],
                    timing=inference_timing,
                    display_state="final" if final_text else "idle",
                    stability={
                        "reason": decision.reason,
                        **decision.evidence,
                        "suppressed_partials": buffer_info["suppressed_partials"],
                    },
                    stream_session_id=buffer_info["stream_session_id"],
                    utterance_sequence=buffer_info["utterance_sequence"],
                    utterance_started_at_ms=buffer_info["utterance_started_at_ms"],
                )
                final_event_published = True
            elif text:
                stability = {
                    "reason": decision.reason,
                    **decision.evidence,
                    "suppressed_partials": buffer_info["suppressed_partials"],
                }
                if decision.state == "stable_partial":
                    buffer_info["stable_partial_text"] = decision.text
                    _publish_utterance_event(
                        r,
                        buffer_info,
                        meeting_id=meeting_id,
                        speaker_user_id=participant_id,
                        speaker_name=buffer_info["speaker_name"],
                        start_ms=buffer_info["start_ms"],
                        end_ms=buffer_info["end_ms"],
                        text=decision.text,
                        is_final=False,
                        utterance_id=buffer_info["utterance_id"],
                        timing=inference_timing,
                        display_state="stable_partial",
                        stability=stability,
                        stream_session_id=buffer_info["stream_session_id"],
                        utterance_sequence=buffer_info["utterance_sequence"],
                        utterance_started_at_ms=buffer_info["utterance_started_at_ms"],
                    )
                else:
                    buffer_info["suppressed_partials"] += 1
                    _trace_event(
                        "PARTIAL_SUPPRESSED",
                        meeting_id=meeting_id,
                        participant_id=participant_id,
                        stream_session_id=stream_session_id,
                        utterance_id=buffer_info["utterance_id"],
                        sequence=sequence,
                        raw_hypothesis=text,
                        **stability,
                    )
            if text:
                buffer_info["previous_hypothesis"] = text
            logger.info(
                "stream_stage=stt_done meeting=%s user=%s utterance=%s stt_ms=%.1f "
                "text_empty=%s final=%s",
                meeting_id, participant_id, buffer_info["utterance_id"], stt_ms,
                not bool(text), is_final,
            )
        except Exception as stt_err:
            logger.exception("stream_stage=stt_error meeting=%s user=%s: %s", meeting_id, participant_id, stt_err)

    # Nếu final inference lỗi/không chạy, chỉ dùng partial đã qua stability gate.
    # Nếu chưa có text đáng tin thì gửi IDLE để cùng bubble nhận dạng được gỡ khỏi UI.
    if is_final and buffer_info["utterance_id"] and not final_event_published:
        final_text = buffer_info["stable_partial_text"]
        _publish_utterance_event(
            r,
            buffer_info,
            final=True,
            meeting_id=meeting_id,
            speaker_user_id=participant_id,
            speaker_name=buffer_info["speaker_name"] or "Participant",
            start_ms=buffer_info["start_ms"],
            end_ms=buffer_info["end_ms"],
            text=final_text,
            is_final=bool(final_text),
            utterance_id=buffer_info["utterance_id"],
            timing=buffer_info.get("last_timing") if LATENCY_DEBUG else None,
            display_state="final" if final_text else "idle",
            stability={
                "reason": "stable_partial_fallback" if final_text else "final_unavailable",
                "suppressed_partials": buffer_info["suppressed_partials"],
            },
            stream_session_id=buffer_info["stream_session_id"],
            utterance_sequence=buffer_info["utterance_sequence"],
            utterance_started_at_ms=buffer_info["utterance_started_at_ms"],
        )

    if is_final and buffer_info["utterance_id"]:
        processed_seconds = buffer_info["total_inference_audio_seconds"]
        reprocess_ratio = (
            processed_seconds / speech_context_sec if speech_context_sec > 0 else 0.0
        )
        logger.info(
            "stream_utterance_metrics=%s",
            json.dumps(
                {
                    "meeting_id": str(meeting_id),
                    "participant_id": str(participant_id),
                    "stream_session_id": stream_session_id,
                    "utterance_id": buffer_info["utterance_id"],
                    "modal_calls_per_utterance": buffer_info["inference_count"],
                    "real_speech_seconds": round(speech_context_sec, 3),
                    "utterance_audio_seconds": round(duration_sec, 3),
                    "total_audio_seconds_processed_by_phowhisper": round(
                        processed_seconds, 3
                    ),
                    "stt_reprocess_ratio": round(reprocess_ratio, 3),
                    "suppressed_partials": buffer_info["suppressed_partials"],
                },
                separators=(",", ":"),
            ),
        )

    # Chưa đủ audio và chưa có boundary: giữ pending để worker restart có thể replay.
    if total_samples and not should_infer and not is_final:
        return

    # Cập nhật last_processed_sequence trong Redis Metadata
    meta_key = f"meeting:{meeting_id}:participant:{participant_id}:meta"
    r.hset(meta_key, mapping={"last_processed_sequence": str(sequence)})

    # Acknowledge TẤT CẢ chunk đã gom vào buffer (không chỉ chunk hiện tại) —
    # nếu không, ~50% chunk nằm pending mãi và worker crash sẽ không replay được
    # (XREADGROUP ">" chỉ giao chunk chưa từng được giao).
    pending_ids = buffer_info.get("msg_ids", [])
    if pending_ids:
        r.xack(stream_key, CONSUMER_GROUP_NAME, *pending_ids)
        buffer_info["msg_ids"] = []

    if is_final:
        buffer_info.update({
            "samples": [],
            "pre_roll": np.empty(0, dtype=np.float32),
            "post_pad_added": False,
            "start_ms": end_ms,
            "last_text": "",
            "previous_hypothesis": "",
            "stable_partial_text": "",
            "suppressed_partials": 0,
            "last_inference_samples": 0,
            "last_inference_at": 0.0,
            "trailing_silence_ms": 0,
            "speech_duration_ms": 0,
            "inference_count": 0,
            "total_inference_audio_seconds": 0.0,
            "last_vad": {},
            "utterance_id": None,
            "utterance_sequence": None,
            "utterance_started_at_ms": None,
            "stream_session_id": None,
            "revision": 0,
        })

    logger.info(
        "stream_stage=chunk_done meeting=%s user=%s seq=%d total_ms=%.1f",
        meeting_id, participant_id, sequence, (time.perf_counter() - chunk_started_at) * 1000,
    )

    if is_end:
        # Ghi cờ SAU khi đã chốt xong: replay marker END lần hai thành no-op, nhưng
        # utterance đang mở vẫn kịp được finalize ở trên.
        if stream_session_id:
            r.hset(meta_key, mapping={"end_consumed_session": stream_session_id})
        audio_buffers.pop(stream_key, None)
        logger.info("Da nhan marker END va hoan tat stream %s", stream_key)


def run_worker():
    """Vòng lặp chính của worker liên tục đọc stream từ Redis."""
    global live_asr_provider, live_asr_startup_error
    logger.info("Khoi dong Streaming STT Worker %s...", WORKER_ID)
    r = get_redis()

    # Chỉ MỘT worker được sở hữu decoder state. Worker thứ hai nằm standby và KHÔNG đọc
    # audio — chờ tới khi lease của chủ hiện tại hết hạn hoặc được nhả.
    leader_lock = acquire_active_consumer_lease(r)
    standby_logged = False
    while leader_lock is None:
        if not standby_logged:
            logger.warning(
                "stream_stt_trace=%s",
                json.dumps({"event_type": "LEASE_DENIED", "worker_id": WORKER_ID,
                            "lease_key": WORKER_LEADER_LOCK_KEY}, separators=(",", ":")),
            )
            standby_logged = True
        time.sleep(2.0)
        leader_lock = acquire_active_consumer_lease(r)
    logger.info(
        "stream_stt_trace=%s",
        json.dumps({"event_type": "LEASE_ACQUIRED", "worker_id": WORKER_ID,
                    "lease_key": WORKER_LEADER_LOCK_KEY}, separators=(",", ":")),
    )

    leadership_lost = threading.Event()
    stop_lease = threading.Event()

    def _renew_leader_lease() -> None:
        interval = max(1.0, WORKER_LEADER_LOCK_TTL_SECONDS / 3)
        while not stop_lease.wait(interval):
            try:
                if not leader_lock.extend(WORKER_LEADER_LOCK_TTL_SECONDS, replace_ttl=True):
                    logger.warning(
                        "stream_stt_trace=%s",
                        json.dumps({"event_type": "LEASE_LOST", "worker_id": WORKER_ID},
                                   separators=(",", ":")),
                    )
                    leadership_lost.set()
                    return
            except Exception:
                logger.exception("Mat active-consumer lease; dung nhan Redis audio moi")
                leadership_lost.set()
                return

    lease_thread = threading.Thread(
        target=_renew_leader_lease, name="streaming-stt-leader-lease", daemon=True
    )
    lease_thread.start()

    db = SessionLocal()

    if os.getenv("LIVE_ASR_PROVIDER", "zipformer").strip().casefold() == "zipformer":
        try:
            live_asr_provider = create_live_asr_provider()
            logger.info(
                "Live ASR READY provider=zipformer load_s=%.3f threads=%s",
                getattr(live_asr_provider, "load_seconds", 0.0),
                os.getenv("ZIPFORMER_NUM_THREADS", "1"),
            )
        except Exception as exc:
            live_asr_startup_error = str(exc)
            live_asr_provider = None
            logger.exception(
                "Live ASR unavailable; recording/canonical pipeline remains active: %s",
                exc,
            )

    # Stage 12 (PLAN A): Warm STT engine ngay khi worker khởi động — Modal GPU nếu
    # STT_BACKEND=modal (gọi 1 lần transcribe để container warm), ngược lại nạp model
    # local. Chạy thread nền để không block vòng lặp đọc stream.
    def _warm_engine() -> None:
        try:
            from src.config import get_settings

            settings = get_settings()
            if os.getenv("LIVE_ASR_PROVIDER", "zipformer").strip().casefold() == "zipformer":
                return
            if settings.stt_backend == "modal":
                status = _warm_modal()
                logger.info("STT engine (Modal GPU) da warm, status=%s", status)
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
        while not leadership_lost.is_set():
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

                # Worker crash có thể để lại chunk chưa đủ window trong PEL.
                # Claim lại sau 30s rồi xử lý trước message mới để không rơi tail.
                try:
                    claimed = r.xautoclaim(
                        stream_key,
                        CONSUMER_GROUP_NAME,
                        WORKER_ID,
                        min_idle_time=30_000,
                        start_id="0-0",
                        count=10,
                    )
                    claimed_messages = claimed[1] if claimed and len(claimed) > 1 else []
                    for msg_id, data in claimed_messages:
                        msg_id_str = msg_id.decode() if isinstance(msg_id, bytes) else msg_id
                        process_stream_chunk(r, db, stream_key, msg_id_str, data)
                except (AttributeError, TypeError):
                    # Redis/FakeRedis cũ chưa có XAUTOCLAIM; message mới vẫn chạy.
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
        stop_lease.set()
        lease_thread.join(timeout=1.0)
        if live_asr_provider is not None:
            live_asr_provider.close()
        db.close()
        try:
            leader_lock.release()
        except Exception:
            pass


if __name__ == "__main__":
    run_worker()
