"""Nối luồng upload MP3 với 4 agent — mảnh còn thiếu mà `models/voice.py` để lại:
"Worker AI sẽ xử lý transcript/summary ở module khác." Đây là module đó.

HAI GIAI ĐOẠN TÁCH RỜI, người dùng bấm từng nút một:

    R2 (audio/{user_id}/{job_id}/{file})
        │  download_file()
        ▼
    transcribe_audio()            <- STT của Tiến (PhoWhisper)
        │  to_meeting_format()    <- bọc thành schema chuẩn có `blocks`
        ▼
    transcript_segments           ══ GIAI ĐOẠN 1 DỪNG Ở ĐÂY (`transcribe_job`)
        │                            user đọc text, rồi mới quyết định có tóm tắt không
        ▼
    run_meeting_pipeline()        <- Curator → Analyst → Critic → Highlighter
        │
        ▼
    summary_items · citations · audio_highlights   ══ GIAI ĐOẠN 2 (`summarize_job`)

VÌ SAO TÁCH: bước 2 tốn tiền LLM (4 agent × nhiều lô) và lâu hơn hẳn bước 1. Có file chỉ cần
lấy chữ ra là xong. Tách rồi thì user thấy transcript ngay sau STT, tự quyết có tóm tắt không,
và khi tóm tắt hỏng thì KHÔNG mất transcript đã chạy — bấm tóm tắt lại, không phải chạy lại STT.

CHẠY Ở ĐÂU: hai hàm này PHẢI chạy ngoài event loop của FastAPI. `transcribe_audio()` nạp model
PhoWhisper và chạy CPU-bound; `run_meeting_pipeline()` gọi LLM hàng chục lần. Endpoint dùng
`BackgroundTasks` với hàm `def` thường (FastAPI đẩy sang threadpool) — xem `endpoints/voice.py`.

CHƯA PHẢI RQ/CELERY THẬT — `.claude/claude.md` §8 vẫn để mở câu hỏi "RQ hay Celery". Khi có RQ,
`transcribe_job(job_id)` / `summarize_job(job_id)` giữ nguyên, chỉ đổi chỗ gọi chúng.

CHƯA CẮT AUDIO HIGHLIGHT THẬT: `AudioHighlight` (mốc thời gian) được ghi đủ, nhưng bước
ffmpeg cắt-ghép thành file MP3 rồi upload lại R2 (`audio_jobs.highlight_object_key`) CHƯA
làm ở đây — xem `nodes/highlighter.py:ffmpeg_command()` đã có sẵn lệnh, chỉ cần thực thi.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.agents.formatting import Transcript, parse_transcript, to_meeting_format
from src.agents.meeting_graph import run_meeting_pipeline
from src.db.enums import AudioJobStatus, CitationSourceType, ClaimType
from src.db.models import AudioHighlight, AudioJob, Citation, SummaryItem, TranscriptSegment
from src.db.session import SessionLocal
from src.services.storage_service import StorageError, get_storage_service
from src.services.transcription import transcribe_audio

logger = logging.getLogger(__name__)

# `on_step` của run_meeting_pipeline() báo tin khi một node VỪA XONG (astream "updates"),
# không phải lúc nó bắt đầu. Nên nhãn phải là tên bước KẾ TIẾP — nếu để tên bước vừa xong,
# progress_stage sẽ hiện lùi một nhịp (đã đo được: sau khi Curator xong, màn hình vẫn hiện
# "nhận dạng giọng nói" thay vì phải chuyển sang "tóm tắt"). "highlighter" xong thì chỉ còn
# việc ghi DB, không có bước LLM nào sau nữa.
NHAN_BUOC_KE_TIEP = {
    "curator": "tóm tắt nội dung (Analyst)",
    "analyst": "kiểm chứng bằng chứng (Critic)",
    "critic": "chọn đoạn nổi bật (Highlighter)",
    "highlighter": "đang lưu kết quả",
}


# ---------------------------------------------------------------------------
# Giai đoạn 1 — voice-to-text
# ---------------------------------------------------------------------------


def transcribe_job(job_id: uuid.UUID) -> None:
    """R2 → PhoWhisper → `transcript_segments`. KHÔNG gọi LLM, không tóm tắt.

    Chạy lại được: transcript cũ (và mọi tóm tắt dựa trên nó) bị xoá trước khi ghi bản mới —
    để không còn `citations` trỏ vào đoạn đã biến mất.
    """
    _chay_mot_giai_doan(job_id, _transcribe, "STT")


def _transcribe(db: Session, job: AudioJob) -> None:
    _xoa_transcript(db, job)
    job.progress_stage = "đang tải file gốc từ R2"
    db.commit()

    tmp_path = _tai_ve_tam(job.source_object_key)
    try:
        job.progress_stage = "nhận dạng giọng nói (PhoWhisper)"
        db.commit()

        ket_qua = transcribe_audio(tmp_path)
    finally:
        os.unlink(tmp_path)

    job.duration_sec = round(ket_qua.duration)
    job.progress_stage = "đang lưu transcript"
    db.commit()

    # Bọc output PHẲNG thật của Tiến thành schema chuẩn — job_id = chính job này.
    meeting_json = to_meeting_format(
        ket_qua.segments_json(),
        title=job.title,
        job_id=str(job.id),
        total_duration_sec=ket_qua.duration,
    )
    tr = parse_transcript(meeting_json, default_title=job.title)
    _ghi_transcript(db, job, tr)


def _ghi_transcript(db: Session, job: AudioJob, tr: Transcript) -> None:
    for s in tr.segments:
        db.add(
            TranscriptSegment(
                job_id=job.id,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                text_raw=s.text_raw,
                text_cleaned=s.text_cleaned or None,
                speaker_label=s.speaker_label,
                speaker_user_id=(uuid.UUID(s.speaker_user_id) if s.speaker_user_id else None),
            )
        )
    db.flush()


# ---------------------------------------------------------------------------
# Giai đoạn 2 — tóm tắt bằng 4 agent
# ---------------------------------------------------------------------------


def summarize_job(job_id: uuid.UUID) -> None:
    """`transcript_segments` (đã có sẵn trong DB) → 4 agent → tóm tắt + trích dẫn + highlight.

    KHÔNG chạy lại STT — đọc transcript từ DB. Nhờ vậy bấm "tóm tắt lại" chỉ tốn tiền LLM,
    không tốn thời gian nạp model PhoWhisper lần nữa.
    """
    _chay_mot_giai_doan(job_id, _summarize, "tóm tắt")


def _summarize(db: Session, job: AudioJob) -> None:
    tr, id_theo_ma = _transcript_tu_db(db, job)
    if not tr.segments:
        raise RuntimeError("Chưa có transcript — cần chạy voice-to-text trước khi tóm tắt")

    _xoa_ket_qua_tom_tat(db, job)
    job.progress_stage = "làm sạch transcript (Curator)"
    db.commit()

    def bao_tien_do(ten_node: str, _snapshot: dict) -> None:
        job.progress_stage = NHAN_BUOC_KE_TIEP.get(ten_node, ten_node)
        db.commit()

    payload = asyncio.run(run_meeting_pipeline(tr, on_step=bao_tien_do))

    if payload.get("pipeline_error"):
        raise RuntimeError(f"Pipeline dừng giữa chừng: {payload['pipeline_error']}")

    _ghi_ket_qua(db, job, tr, id_theo_ma, payload)


def _transcript_tu_db(db: Session, job: AudioJob) -> tuple[Transcript, dict[str, uuid.UUID]]:
    """Dựng lại `Transcript` (có `blocks`) từ các dòng `transcript_segments` đã lưu.

    Trả kèm map mã ngắn (`"S12"`) → UUID thật của dòng DB, để `citations` ghi sau này trỏ
    đúng đoạn. Mã ngắn được sinh lại theo THỨ TỰ THỜI GIAN — trùng khít với mã mà
    `to_meeting_format()` đã dùng ở giai đoạn 1, nên chạy tóm tắt lại vẫn ra cùng mã.
    """
    rows = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.job_id == job.id)
        .order_by(TranscriptSegment.start_ms, TranscriptSegment.id)
    ).all()

    # to_meeting_format() nhận giây (đầu ra thô của STT); ms → s → ms là phép làm tròn
    # thuận nghịch nên không lệch, và tái dùng đúng logic chia block của giai đoạn 1.
    items = [
        {
            "text": r.text_cleaned or r.text_raw or "",
            "start": r.start_ms / 1000,
            "duration": (r.end_ms - r.start_ms) / 1000,
            "speaker_label": r.speaker_label,
            "speaker_user_id": str(r.speaker_user_id) if r.speaker_user_id else None,
        }
        for r in rows
    ]
    meeting_json = to_meeting_format(
        items,
        title=job.title,
        job_id=str(job.id),
        total_duration_sec=job.duration_sec,
    )
    tr = parse_transcript(meeting_json, default_title=job.title)
    id_theo_ma = {f"S{i}": r.id for i, r in enumerate(rows)}
    return tr, id_theo_ma


def _ghi_ket_qua(
    db: Session,
    job: AudioJob,
    tr: Transcript,
    id_theo_ma: dict[str, uuid.UUID],
    payload: dict,
) -> None:
    """Ghi summary_items / citations / audio_highlights.

    `flush()` sau khi thêm summary_items (không flush từng dòng) để lấy UUID thật do DB sinh,
    dùng làm `citations.claim_id` ở vòng sau.
    """
    seg_theo_ma = {s.id: s for s in tr.segments}

    summary = payload.get("summary")
    if summary:
        job.summary_text = summary.get("overview")
        diem_theo_noi_dung = {c["content"]: c for c in payload.get("critique", [])}

        item_rows: list[tuple[dict, SummaryItem]] = []
        for i, item in enumerate(summary["items"]):
            diem = diem_theo_noi_dung.get(item["content"])
            row = SummaryItem(
                job_id=job.id,
                order_index=i,
                topic=item.get("topic"),
                content=item["content"],
                confidence=diem["confidence"] if diem else 1.0,
            )
            db.add(row)
            item_rows.append((item, row))
        db.flush()

        for item, row in item_rows:
            for e in item["evidence"]:
                seg_id = id_theo_ma.get(e["segment_id"])
                seg = seg_theo_ma.get(e["segment_id"])
                if seg_id is None or seg is None:
                    continue  # Analyst/Critic đã lọc mã đoạn bịa — không nên xảy ra
                db.add(
                    Citation(
                        claim_type=ClaimType.SUMMARY_ITEM,
                        claim_id=row.id,
                        source_type=CitationSourceType.TRANSCRIPT_SEGMENT,
                        source_id=seg_id,
                        quote=e["quote"],
                        start_ms=seg.start_ms,
                        end_ms=seg.end_ms,
                    )
                )

    for i, h in enumerate(payload.get("highlights", [])):
        db.add(
            AudioHighlight(
                job_id=job.id,
                order_index=i,
                start_ms=h["start_ms"],
                end_ms=h["end_ms"],
                label=h["label"],
            )
        )


# ---------------------------------------------------------------------------
# Chạy cả hai giai đoạn (worker CLI dùng)
# ---------------------------------------------------------------------------


def process_audio_job(job_id: uuid.UUID) -> None:
    """Chạy liền STT + tóm tắt — dùng cho `scripts/process_audio_jobs.py` (không có UI bấm nút).

    Tóm tắt hỏng thì transcript vẫn còn nguyên trong DB, chỉ `status` là `error`.
    """
    transcribe_job(job_id)

    db = SessionLocal()
    try:
        job = db.get(AudioJob, job_id)
        van_on = job is not None and job.status == AudioJobStatus.DONE
    finally:
        db.close()

    if van_on:
        summarize_job(job_id)


# ---------------------------------------------------------------------------
# Khung chạy chung: mở/đóng session, đặt status, nuốt lỗi thành `status=error`
# ---------------------------------------------------------------------------


def danh_dau_job_mo_coi() -> int:
    """Đánh dấu lỗi cho mọi job còn `processing` lúc server khởi động. Trả về số job đã sửa.

    VÌ SAO CẦN: hai bước AI chạy bằng `BackgroundTasks` — tức là NẰM TRONG tiến trình web.
    Server tắt/restart (Ctrl+C, `--reload` khi sửa code, deploy) là task chết ngay lập tức,
    nhưng dòng DB vẫn nằm nguyên ở `processing`. Job đó thành "ma": giao diện quay vòng vô
    tận, và cả endpoint lẫn `_chay_mot_giai_doan()` đều chặn không cho chạy lại vì tưởng nó
    đang chạy dở. Không có hàm này thì user KHÔNG có cách nào cứu, phải sửa tay trong DB.

    An toàn vì suy luận này luôn đúng với `BackgroundTasks`: vừa khởi động thì chưa thể có
    job nào của tiến trình này đang chạy, nên `processing` chắc chắn là rác của lần trước.
    KHI CHUYỂN SANG RQ/CELERY PHẢI BỎ HÀM NÀY — lúc đó worker chạy ở tiến trình riêng, web
    restart không giết job, và hàm này sẽ giết oan job đang chạy thật.
    """
    db = SessionLocal()
    try:
        mo_coi = db.scalars(
            select(AudioJob).where(AudioJob.status == AudioJobStatus.PROCESSING)
        ).all()
        for job in mo_coi:
            job.status = AudioJobStatus.ERROR
            job.error_message = (
                "Máy chủ khởi động lại khi đang xử lý dở. Bấm chạy lại để tiếp tục."
            )
            job.progress_stage = None
        db.commit()
        return len(mo_coi)
    finally:
        db.close()


def _chay_mot_giai_doan(
    job_id: uuid.UUID,
    ham: Callable[[Session, AudioJob], None],
    ten: str,
) -> None:
    db = SessionLocal()
    try:
        job = db.get(AudioJob, job_id)
        if job is None:
            logger.error("Không tìm thấy audio_job %s", job_id)
            return
        # Chặn chạy đè: bấm nút hai lần, hoặc worker CLI trùng với nút trên giao diện.
        if job.status == AudioJobStatus.PROCESSING:
            logger.info("Job %s đang chạy dở, bỏ qua yêu cầu %s", job_id, ten)
            return

        job.status = AudioJobStatus.PROCESSING
        job.error_message = None
        db.commit()

        ham(db, job)

        job.status = AudioJobStatus.DONE
        job.progress_stage = None
        job.completed_at = datetime.now(UTC)
        db.commit()

    except Exception as exc:
        db.rollback()
        job = db.get(AudioJob, job_id)
        if job is not None:
            job.status = AudioJobStatus.ERROR
            job.error_message = f"[{ten}] {exc}"[:2000]
            job.progress_stage = None
            db.commit()
        logger.exception("Bước %s của audio_job %s thất bại", ten, job_id)
    finally:
        db.close()


def _tai_ve_tam(object_key: str) -> str:
    """Tải file từ R2 xuống một file tạm trên đĩa — `transcribe_audio()` cần path thật."""
    storage = get_storage_service()
    try:
        raw = storage.download_file(object_key)
    except StorageError as exc:
        raise RuntimeError(f"Không tải được file gốc từ R2 ({object_key})") from exc

    suffix = Path(object_key).suffix or ".mp3"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(raw)
        return f.name


# ---------------------------------------------------------------------------
# Dọn kết quả cũ trước khi chạy lại
# ---------------------------------------------------------------------------
# `citations.claim_id`/`source_id` cố ý KHÔNG có FK (đa hình — xem `db/enums.py`), nên DB
# không tự xoá giúp. Phải xoá tay, và phải xoá TRƯỚC dòng mà chúng trỏ tới.


def _xoa_ket_qua_tom_tat(db: Session, job: AudioJob) -> None:
    ma_y = select(SummaryItem.id).where(SummaryItem.job_id == job.id)
    db.execute(
        delete(Citation).where(
            Citation.claim_type == ClaimType.SUMMARY_ITEM,
            Citation.claim_id.in_(ma_y),
        )
    )
    db.execute(delete(SummaryItem).where(SummaryItem.job_id == job.id))
    db.execute(delete(AudioHighlight).where(AudioHighlight.job_id == job.id))
    job.summary_text = None
    job.highlight_object_key = None
    db.flush()


def _xoa_transcript(db: Session, job: AudioJob) -> None:
    _xoa_ket_qua_tom_tat(db, job)
    ma_doan = select(TranscriptSegment.id).where(TranscriptSegment.job_id == job.id)
    db.execute(
        delete(Citation).where(
            Citation.source_type == CitationSourceType.TRANSCRIPT_SEGMENT,
            Citation.source_id.in_(ma_doan),
        )
    )
    db.execute(delete(TranscriptSegment).where(TranscriptSegment.job_id == job.id))
    db.flush()
