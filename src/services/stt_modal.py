"""Client gọi PhoWhisper + diarization trên Modal.

    modal deploy modal_app.py

Khi `STT_BACKEND=modal`, cả STT lẫn tách người nói chạy trên cloud (`pipeline_stream`).
Máy local chỉ gửi file và nhận turns — không nạp PhoWhisper/sherpa.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from src.config import get_settings
from src.services.meeting_lexicon import correct_meeting_entities, resolve_meeting_hotwords
from src.services.transcript_postprocess import clean_transcript_text
from src.services.transcription import TimedWord, sanitize_hotwords

logger = logging.getLogger(__name__)


class ModalSTTError(RuntimeError):
    """Không gọi được STT/pipeline trên Modal."""


# Phải TRÙNG với `modal_app.DIAR_PROGRESS_DICT` — hai tiến trình khác nhau gặp nhau ở
# đúng cái tên này; lệch tên là thanh tiến độ im lặng đứng im.
DIAR_PROGRESS_DICT = "p034-diarize-progress"


def _wait_cancellable_call(call, on_tick=None):
    """Persist a Modal FunctionCall ID and poll it with logical cancel checkpoints.

    `on_tick` chạy mỗi vòng chờ (~1s). Vòng lặp này vốn đã phải quay đều để kiểm tra huỷ,
    nên nó là chỗ RẺ NHẤT để đọc thêm tiến độ — không cần thêm thread hay timer nào.
    """
    from modal.exception import TimeoutError as ModalTimeoutError

    from src.services import operation_service

    run_id = operation_service.current_run_id()
    if run_id is None:
        return call.get()
    call_id = str(call.object_id)
    if not operation_service.attach_modal_call(run_id, call_id):
        call.cancel()
        raise operation_service.OperationCanceled(f"Operation {run_id} đã bị huỷ")
    try:
        while True:
            operation_service.check_active(run_id)
            if on_tick is not None:
                try:
                    on_tick()
                except Exception:  # noqa: BLE001
                    pass  # đọc tiến độ hỏng không được làm chết lượt chờ kết quả
            try:
                return call.get(timeout=1.0)
            except (ModalTimeoutError, TimeoutError):
                continue
    finally:
        operation_service.clear_modal_call(run_id, call_id)


def prewarm_stt_modal() -> str:
    """Start PhoWhisper in background without sending audio or blocking the API."""
    worker = _lay_lop_gpu()()
    call = worker.warmup.spawn()
    return str(call.object_id)


def _clean_words_by_language(raw_words: list[dict], hotwords: str | None) -> str:
    """Post-process contiguous language spans without damaging the other language."""
    spans: list[tuple[str, list[str]]] = []
    for word in raw_words:
        text = str(word.get("text") or "").strip()
        if not text:
            continue
        language = str(word.get("language") or "multi")
        if spans and spans[-1][0] == language:
            spans[-1][1].append(text)
        else:
            spans.append((language, [text]))

    cleaned_spans = []
    for language, tokens in spans:
        text = " ".join(tokens)
        if language == "vi":
            text = correct_meeting_entities(text, hotwords)
        text = clean_transcript_text(text, language=language)
        if text:
            cleaned_spans.append(text)
    return " ".join(cleaned_spans).strip()


PROBE_GIAY = 30.0


def _cat_dau_file(audio_bytes: bytes, giay: float = PROBE_GIAY) -> bytes:
    """Cắt `giay` giây đầu để probe, tránh tải cả file lên Modal hai lần.

    `probe_context` chỉ đọc 30 giây đầu (AUTO_CONTEXT_SECONDS), nhưng trước đây vẫn gửi
    NGUYÊN file. Đo thật (file 13,2 MB): probe mất 18-24s, gần hết là thời gian tải —
    rồi pipeline ngay sau đó tải lại chính file đó lần nữa.

    Hỏng ffmpeg thì trả nguyên bytes: chậm như cũ nhưng vẫn chạy, không làm hỏng job.
    """
    import shutil
    import subprocess
    import tempfile

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return audio_bytes

    try:
        with tempfile.TemporaryDirectory() as thu_muc:
            nguon = Path(thu_muc) / "nguon"
            dich = Path(thu_muc) / "dau.mp3"
            nguon.write_bytes(audio_bytes)
            subprocess.run(
                [ffmpeg, "-y", "-i", str(nguon), "-t", str(giay),
                 "-c:a", "libmp3lame", "-b:a", "64k", str(dich)],
                check=True, capture_output=True, timeout=120,
            )
            cat = dich.read_bytes()
            return cat if cat else audio_bytes
    except Exception as exc:
        logger.warning("Cắt đầu file để probe thất bại, gửi nguyên file: %s", exc)
        return audio_bytes


def _tu_trong_turn(
    raw_words: list[dict], bat_dau_s: float, dai_s: float
) -> list[dict] | None:
    """Các từ rơi vào khoảng thời gian của một turn, dạng gọn để lưu JSONB.

    Cắt theo TÂM của từ chứ không theo mép: `_assign_turns` bên Modal gán speaker cũng bằng
    tâm từ (`mid = (start + end) / 2`), nên dùng cùng quy tắc thì mảng từ khớp đúng những từ
    đã gộp vào turn đó. Cắt theo mép sẽ nhặt nhầm từ nằm vắt qua ranh giới.

    Trả None khi không từ nào có xác suất — để cột `words` là NULL thay vì mảng vô dụng,
    giữ đúng nghĩa "không đo được" như `confidence IS NULL`.
    """
    ket_s = bat_dau_s + dai_s
    ra: list[dict] = []
    for w in raw_words:
        try:
            bd, kt = float(w["start"]), float(w["end"])
        except (KeyError, TypeError, ValueError):
            continue
        tam = (bd + kt) / 2
        if not (bat_dau_s <= tam < ket_s):
            continue
        p = w.get("probability")
        ra.append(
            {
                "text": str(w.get("text") or ""),
                "start_ms": int(round(bd * 1000)),
                "end_ms": int(round(kt * 1000)),
                "p": round(float(p), 4) if p is not None else None,
            }
        )
    if not ra or all(x["p"] is None for x in ra):
        return None
    return ra


def _detect_audio_hotwords(
    worker, audio_bytes: bytes, existing: str | None
) -> tuple[str | None, str, dict]:
    """Probe audio, chọn ngôn ngữ và ngữ cảnh bằng corpus cục bộ."""
    try:
        probe_args = {
            "hotwords": sanitize_hotwords(existing) or "",
        }
        probe_audio = _cat_dau_file(audio_bytes)
        from src.services import operation_service

        if operation_service.current_run_id() is not None:
            probe = _wait_cancellable_call(
                worker.probe_context.spawn(probe_audio, **probe_args)
            )
        else:
            probe = worker.probe_context.remote(probe_audio, **probe_args)
    except Exception as exc:
        logger.warning("Modal context probe thất bại, tiếp tục không auto-context: %s", exc)
        return sanitize_hotwords(existing), "vi", {}
    # GIỮ "vi" cho họp tiếng Việt — ĐÃ THỬ "bilingual" và PHẢI HOÀN NGUYÊN.
    #
    # Đo qua đúng đường production (`.tmp/verify_production.py`, 9 file):
    #   vi        -> WER 7,00%
    #   bilingual -> WER 16,96%   (tệ hơn 2,4 lần)
    #
    # Lý do: chế độ song ngữ dùng `language=None` + BILINGUAL_MEETING_INITIAL_PROMPT,
    # mà prompt đó KHÔNG có hướng dẫn định dạng số như MEETING_INITIAL_PROMPT. Kết quả
    # là số bị đọc thành chữ ("2026" -> "hai nghìn không trăm hai mươi sáu",
    # "371 tỷ" -> "ba trăm bảy mươi mốt tỷ") — hỏng nặng với biên bản họp, nơi con số
    # là thông tin cốt lõi.
    #
    # Bench (`.tmp/bench_bilingual.py`) từng đo multi TỐT HƠN (6,59% vs 7,00%) vì nó gọi
    # thẳng `_chay_stt`, bỏ qua chuẩn hoá số của production -> phép so đó không phản ánh
    # đường thật.
    #
    # `BILINGUAL_MEETING_INITIAL_PROMPT` NAY ĐÃ được bổ sung ví dụ định dạng số, nhưng
    # chưa đo lại qua đường production nên vẫn giữ "vi". Muốn bật lại: đổi "vi" thành
    # "bilingual" ở dòng dưới rồi chạy `.tmp/verify_production.py` để xác nhận WER
    # KHÔNG tệ đi trước khi giữ.
    language = "en" if probe.get("language") == "en" else "vi"
    if language == "en":
        resolved = sanitize_hotwords(existing)
    else:
        resolved = resolve_meeting_hotwords(
            context_text=str(probe.get("text") or ""),
            explicit=existing,
        )
    return resolved, language, probe


def _lay_lop_gpu():
    import modal

    settings = get_settings()
    try:
        return modal.Cls.from_name(
            settings.modal_app_name,
            settings.modal_class_name,
            environment_name=settings.modal_environment,
        )
    except Exception as exc:
        raise ModalSTTError(
            f"Không tìm thấy app '{settings.modal_app_name}' trên Modal. "
            "Deploy trước bằng: modal deploy modal_app.py"
        ) from exc


def transcribe_file_modal(
    audio_path: str | Path,
    on_progress: Callable[[int], None] | None = None,
    hotwords: str | None = None,
    *,
    skip_context_probe: bool = False,
    beam_size: int | None = None,
) -> tuple[list[TimedWord], str, float, dict]:
    """STT thuần trên Modal (không diarize)."""
    settings = get_settings()
    du_lieu = Path(audio_path).read_bytes()
    lop_gpu = _lay_lop_gpu()
    worker = lop_gpu()
    t0 = time.perf_counter()
    probe_t0 = time.perf_counter()
    if skip_context_probe:
        # Cửa sổ live rất ngắn và chạy liên tục; probe từng cửa sổ chỉ làm tăng latency.
        # Vẫn dùng tiếng Việt và hotword đã cấu hình giống production meeting.
        resolved_hotwords, probe_language, probe = sanitize_hotwords(hotwords), "vi", {}
    else:
        resolved_hotwords, probe_language, probe = _detect_audio_hotwords(
            worker, du_lieu, hotwords
        )
    context_probe_s = time.perf_counter() - probe_t0

    kq = None
    effective_beam_size = beam_size or settings.whisper_beam_size
    request_language = "vi" if skip_context_probe else f"auto_{probe_language}"
    try:
        call_args = {
            "beam_size": effective_beam_size,
            "hotwords": sanitize_hotwords(resolved_hotwords) or "",
            "language": request_language,
        }
        from src.services import operation_service

        if operation_service.current_run_id() is not None:
            # A blocking `.remote()`/generator has no externally addressable handle.
            # Spawn the existing non-generator method so cancel API can stop exact GPU input.
            kq = _wait_cancellable_call(worker.transcribe.spawn(du_lieu, **call_args))
        elif skip_context_probe and on_progress is None:
            # Live preview không dùng progress nội bộ của GPU. Một RPC duy nhất giảm
            # round-trip và không chạy generator polling cho mỗi cửa sổ ngắn.
            kq = worker.transcribe.remote(du_lieu, **call_args)
        else:
            for buoc in worker.transcribe_stream.remote_gen(du_lieu, **call_args):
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

    language = str(kq.get("language") or probe_language)

    raw_words = list(kq["words"])
    words = [
        TimedWord(
            text=w["text"],
            start=float(w["start"]),
            end=float(w["end"]),
            confidence=(
                float(w["probability"]) if w.get("probability") is not None else None
            ),
        )
        for w in raw_words
    ]
    so_do = {
        "t_gpu_s": kq["t_gpu_s"],
        "t_decode_s": kq["t_decode_s"],
        "t_nap_model_s": kq["t_nap_model_s"],
        "container_lanh": kq["container_lanh"],
        "gpu": kq["gpu"],
        "t_tong_client_s": t_mang,
        "t_context_probe_s": context_probe_s,
        "resolved_hotwords": resolved_hotwords or "",
        "beam_size": effective_beam_size,
        "language": language,
        "detected_language": probe.get("detected_language", ""),
        "language_probability": probe.get("language_probability", 0.0),
        "model": kq.get("model", probe.get("model", "")),
        "language_regions": kq.get("language_regions", []),
        "t_mang_va_cho_s": t_mang
        - kq["t_gpu_s"]
        - kq["t_decode_s"]
        - kq["t_nap_model_s"],
    }
    logger.info(
        "Modal STT: gpu=%.1fs mạng+chờ=%.1fs lạnh=%s",
        so_do["t_gpu_s"],
        so_do["t_mang_va_cho_s"],
        so_do["container_lanh"],
    )
    text = _clean_words_by_language(raw_words, resolved_hotwords)
    return words, text, float(kq["audio_duration_s"]), so_do


def diarize_and_transcribe_modal(
    audio_path: str | Path,
    *,
    num_speakers: int | None = None,
    cluster_threshold: float | None = None,
    hotwords: str | None = None,
    on_progress: Callable[[dict[str, int]], None] | None = None,
    fast_live: bool = False,
    on_stt_ready: Callable[[dict], None] | None = None,
):
    """STT + diarization đầy đủ trên Modal."""
    from src.services.diarization import DiarizationSegment
    from src.services.diarize_stt import DiarizeSTTResult, SpeakerTurn

    settings = get_settings()

    # Full-audio split execution:
    # - PhoWhisper GPU handles STT only
    # - DiarizeCPU handles global diarization only
    # - NO chunking: both receive the entire original audio
    # Sequential execution intentionally matches the current single-modal-call
    # cancellation model and avoids STT/diarization GIL contention in one container.
    import modal
    from src.services import operation_service
    from src.services.diarize_stt import _assign_words_to_turns

    t_split = time.perf_counter()

    if on_progress:
        on_progress({"stt": 1, "diarize": 1})

    # Canonical path keeps production quality:
    # fast_live=False -> context probe ON + configured production beam size.
    # fast_live=True  -> existing low-latency behavior.
    def _stt_progress(pct: int) -> None:
        if on_progress:
            on_progress({"stt": int(pct), "diarize": 1})

    words, text, audio_duration_s, stt_metrics = transcribe_file_modal(
        audio_path,
        on_progress=_stt_progress if on_progress else None,
        hotwords=hotwords,
        skip_context_probe=fast_live,
        beam_size=1 if fast_live else settings.whisper_beam_size,
    )

    if on_stt_ready:
        on_stt_ready(
            {
                "loai": "stt_ready",
                "words": [
                    {
                        "text": word.text,
                        "start": word.start,
                        "end": word.end,
                        "probability": word.confidence,
                    }
                    for word in words
                ],
                "text": text,
                "audio_duration_s": audio_duration_s,
                "stt_s": float(stt_metrics.get("t_gpu_s") or 0),
            }
        )

    if on_progress:
        on_progress({"stt": 100, "diarize": 1})

    diar_cls = modal.Cls.from_name(
        settings.modal_app_name,
        "DiarizeCPU",
        environment_name=settings.modal_environment,
    )
    diar_worker = diar_cls()

    diar_args = {
        "num_speakers": int(num_speakers) if num_speakers else -1,
        "cluster_threshold": (
            float(cluster_threshold)
            if cluster_threshold is not None
            else settings.diarization_cluster_threshold
        ),
        "merge_gap_s": settings.diarization_merge_gap_s,
    }

    # Full original audio, never chunks.
    audio_bytes = Path(audio_path).read_bytes()

    # Kênh tiến độ diarization.
    #
    # `chay` được gọi bằng `.spawn()` để cancel API dừng được đúng input đang chạy — mà một
    # `.spawn()` thì chỉ trả đúng một kết quả cuối, không có chỗ nhét tiến độ. Nên worker
    # ghi phần trăm vào `modal.Dict` còn ở đây đọc ra ngay trong vòng chờ-huỷ vốn đã quay
    # mỗi giây. Giữ được CẢ tiến độ lẫn khả năng huỷ, thay vì phải đổi cái này lấy cái kia.
    progress_key = uuid.uuid4().hex
    diar_args["progress_key"] = progress_key
    bang_tien_do = None
    if on_progress:
        try:
            bang_tien_do = modal.Dict.from_name(
                DIAR_PROGRESS_DICT,
                create_if_missing=True,
                environment_name=settings.modal_environment,
            )
        except Exception:  # noqa: BLE001
            logger.warning("Không mở được bảng tiến độ diarize; thanh sẽ đứng im", exc_info=True)

    # ƯỚC LƯỢNG THEO THỜI GIAN, và phải nói rõ đây là ước lượng chứ không phải số đo.
    #
    # Đã thử lấy tiến độ THẬT từ sherpa và ĐO ĐƯỢC là không có: `engine.process(callback=...)`
    # chỉ gọi callback ĐÚNG MỘT LẦN cho file 600s (xem `tien_do_so_lan_callback` trả về từ
    # `DiarizeCPU.chay`). Nên không tồn tại tín hiệu tăng dần nào để mà đọc.
    #
    # Bù lại, thời gian diarize rất dễ đoán vì nó gần như tuyến tính theo độ dài audio: đo
    # thật 600s audio -> 16-22s diarize (~3-3,7% thời lượng). Lấy hệ số 5% cho rộng tay: thà
    # thanh chạy chậm hơn thực tế rồi nhảy nốt, còn hơn chạy tới 99% xong đứng đó chờ.
    #
    # Kênh Dict vẫn giữ và vẫn được ưu tiên: nếu bản sherpa sau này báo dày hơn thì số THẬT
    # sẽ tự động thắng số ước lượng, không phải sửa gì thêm.
    t_diar_bat_dau = time.perf_counter()
    du_kien_s = max(5.0, float(audio_duration_s or 0) * 0.05)

    def _doc_tien_do() -> None:
        if not on_progress:
            return
        pct = bang_tien_do.get(progress_key, None) if bang_tien_do is not None else None
        if not isinstance(pct, int):
            troi = time.perf_counter() - t_diar_bat_dau
            # Trần 95 chứ không phải 99: chạm 99 rồi đứng im trông y như treo, đúng thứ
            # thay đổi này sinh ra để bỏ đi.
            pct = int(min(95.0, troi / du_kien_s * 100.0))
        # Kẹp trong [1, 99]: 0 nhìn như chưa chạy, còn 100 là mốc chỉ được đặt sau khi
        # kết quả đã thật sự về tay ở dưới.
        on_progress({"stt": 100, "diarize": max(1, min(99, pct))})

    try:
        if operation_service.current_run_id() is not None:
            diar_raw = _wait_cancellable_call(
                diar_worker.chay.spawn(audio_bytes, **diar_args),
                on_tick=_doc_tien_do,
            )
        else:
            diar_raw = diar_worker.chay.remote(audio_bytes, **diar_args)
    finally:
        # Worker tự dọn khoá trong `finally`, nhưng nếu container bị giết giữa chừng thì
        # không kịp — dọn thêm ở đây để Dict không phình theo từng lượt chạy.
        if bang_tien_do is not None:
            try:
                bang_tien_do.pop(progress_key)
            except Exception:  # noqa: BLE001
                pass

    diar = [
        DiarizationSegment(
            speaker=item["speaker"],
            start=float(item["start"]),
            end=float(item["end"]),
        )
        for item in diar_raw.get("segments", [])
    ]

    turns = _assign_words_to_turns(
        words,
        diar,
        merge_gap_s=settings.diarization_merge_gap_s,
    )

    if on_progress:
        on_progress({"stt": 100, "diarize": 100})

    wall_s = time.perf_counter() - t_split

    return DiarizeSTTResult(
        turns=turns,
        diarization=diar,
        audio_duration_s=audio_duration_s,
        diarize_s=float(diar_raw.get("t_diar_s") or 0),
        stt_s=float(stt_metrics.get("t_gpu_s") or 0),
        wall_s=wall_s,
        mode="align",
        parallel=False,
    )

    du_lieu = Path(audio_path).read_bytes()
    lop_gpu = _lay_lop_gpu()
    worker = lop_gpu()
    t0 = time.perf_counter()
    probe_t0 = time.perf_counter()

    # Báo tiến độ TRƯỚC khi probe: bước này đo được ~36s (file 14,6 phút) và trong suốt
    # thời gian đó cả hai thanh đều 0%, nên giao diện hiện "đang phân tích..." đứng im —
    # người dùng tưởng treo. Đẩy một mốc nhỏ để thấy hệ thống đã bắt đầu làm việc.
    if on_progress:
        on_progress({"stt": 1, "diarize": 1})

    if fast_live:
        resolved_hotwords, probe_language = sanitize_hotwords(hotwords), "vi"
    else:
        resolved_hotwords, probe_language, _probe = _detect_audio_hotwords(
            worker, du_lieu, hotwords
        )
    context_probe_s = time.perf_counter() - probe_t0

    if on_progress:
        on_progress({"stt": 2, "diarize": 2})

    # None / không hợp lệ → -1 (auto trên Modal)
    n_spk = (
        int(num_speakers)
        if num_speakers is not None and num_speakers >= 1
        else -1
    )
    thr = (
        float(cluster_threshold)
        if cluster_threshold is not None
        else settings.diarization_cluster_threshold
    )

    kq = None
    try:
        from src.services import operation_service

        call_args = {
            "beam_size": 1 if fast_live else settings.whisper_beam_size,
            "num_speakers": n_spk,
            "cluster_threshold": thr,
            "merge_gap_s": settings.diarization_merge_gap_s,
            "hotwords": sanitize_hotwords(resolved_hotwords) or "",
            "language": "vi" if fast_live else f"auto_{probe_language}",
        }
        if operation_service.current_run_id() is not None:
            # `pipeline_stream` is a generator and Modal 1.5.3 rejects `.spawn()` for
            # generators. `pipeline` is a thin non-generator wrapper over the same `_pipeline`.
            kq = _wait_cancellable_call(worker.pipeline.spawn(du_lieu, **call_args))
        else:
            for buoc in worker.pipeline_stream.remote_gen(du_lieu, **call_args):
                if buoc.get("loai") == "stt_ready":
                    if on_stt_ready:
                        on_stt_ready(buoc)
                elif buoc.get("loai") == "tien_do":
                    if on_progress:
                        on_progress(
                            {
                                "stt": int(buoc.get("stt", 0)),
                                "diarize": int(buoc.get("diarize", 0)),
                            }
                        )
                else:
                    kq = buoc
    except Exception as exc:
        raise ModalSTTError(f"Gọi Modal pipeline thất bại: {exc}") from exc

    if kq is None:
        raise ModalSTTError("Modal pipeline không trả về kết quả cuối")

    language = str(kq.get("language") or probe_language)

    if on_progress:
        on_progress({"stt": 100, "diarize": 100})

    raw_words_all = list(kq.get("words") or [])
    turns = []
    for raw_turn in kq.get("turns", []):
        turn_language = str(raw_turn.get("language") or language)
        corrected = raw_turn["text"]
        if turn_language == "vi":
            corrected = correct_meeting_entities(corrected, resolved_hotwords)
        text = clean_transcript_text(corrected, language=turn_language)
        if text:
            turns.append(
                SpeakerTurn(
                    speaker=raw_turn["speaker"],
                    text=text,
                    start=float(raw_turn["start"]),
                    duration=float(raw_turn["duration"]),
                    confidence=(
                        float(raw_turn["confidence"])
                        if raw_turn.get("confidence") is not None
                        else None
                    ),
                    words=_tu_trong_turn(
                        raw_words_all,
                        float(raw_turn["start"]),
                        float(raw_turn["duration"]),
                    ),
                )
            )
    diar = [
        DiarizationSegment(
            speaker=s["speaker"],
            start=float(s["start"]),
            end=float(s["end"]),
        )
        for s in kq.get("diarization", [])
    ]

    wall_client = time.perf_counter() - t0
    logger.info(
        "Modal pipeline: probe=%.1fs context=%r stt=%.1fs diarize=%.1fs wall_modal=%.1fs client=%.1fs lạnh=%s turns=%d",
        context_probe_s,
        resolved_hotwords,
        kq.get("stt_s", 0),
        kq.get("diarize_s", 0),
        kq.get("wall_s", 0),
        wall_client,
        kq.get("container_lanh"),
        len(turns),
    )

    return DiarizeSTTResult(
        turns=turns,
        diarization=diar,
        audio_duration_s=float(kq["audio_duration_s"]),
        diarize_s=float(kq.get("diarize_s", 0)),
        stt_s=float(kq.get("stt_s", 0)),
        wall_s=float(kq.get("wall_s", wall_client)),
        mode="align",
        parallel=bool(kq.get("parallel", True)),
    )
