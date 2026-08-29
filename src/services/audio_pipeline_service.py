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
    run_meeting_pipeline()        <- Curator → (Analyst ∥ Fact Extractor) → Critic → Highlighter
        │
        ▼
    summary_items · citations · audio_highlights · facts   ══ GIAI ĐOẠN 2 (`summarize_job`)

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
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from rq import get_current_job
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.agents.formatting import Transcript, parse_transcript, to_meeting_format
from src.agents.meeting_graph import run_meeting_pipeline
from src.agents.nodes.curator import curate_segments_sync
from src.config import get_settings
from src.db.enums import AudioJobStatus, CitationSourceType, ClaimType, FactSourceType, FactType
from src.db.models import (
    TEXT_CLEANED_BY_CURATOR,
    AudioHighlight,
    AudioJob,
    Citation,
    Fact,
    Message,
    SummaryItem,
    TranscriptSegment,
)
from src.db.session import SessionLocal
from src.services import job_progress, operation_service
from src.services.agent_telemetry_service import agent_user_context
from src.services.confidence_scorer import ConfidenceScorer
from src.services.risk_assessor_router import prewarm_risk_assessor
from src.services.storage_service import StorageError, get_storage_service
from src.services.transcription import transcribe_audio

logger = logging.getLogger(__name__)

# Giãn cách tối thiểu giữa hai lần ghi tiến độ xuống DB. Một commit lên Neon mất
# ~930ms, mà Modal yield mỗi 0,4s — không giãn thì phần chờ DB lớn hơn cả STT
# (đo file 28 phút: 918 lần yield = 855s chờ DB, nhiều hơn 367s STT thật).
#
# 2,0s: file 28 phút còn 143 commit (~2,2 phút) thay vì 918 commit (~14,2 phút).
# Thanh tiến độ vẫn nhích mỗi ~2,6s nên người dùng không thấy đứng hình.
# Không hạ thấp hơn: commit mất ~0,93s nên dưới ~1,2s là gần như commit liên tục lại.
# (Đo: 1,3s và 1,5s cho kết quả hệt nhau — 169 commit — vì tiến độ chỉ đổi khi phần
# trăm nhảy số, không phải mỗi lần Modal yield.)
GIAN_CACH_TIEN_DO_S = 2.0

def commit_hoi_phuc(db: Session, job_id: uuid.UUID) -> AudioJob:
    """`db.commit()` chịu được kết nối đã chết trong lúc chờ lâu. Trả về `job` còn dùng được.

    Vì sao cần: bước STT chờ Modal 6–8 phút mà không chạm DB. ĐO THẬT trên job thất
    bại: kết nối nằm im **453 giây** rồi commit kế tiếp nổ
    `psycopg2.OperationalError: SSL connection has been closed unexpectedly`,
    vứt bỏ toàn bộ 7 phút xử lý đã xong.

    (Một phép thử 400 giây trước đó báo "kết nối vẫn sống" — nhưng nó thử THIẾU ngưỡng
    so với 453s thật, nên kết luận đó sai. Đừng tin lại con số 400s.)

    `pool_pre_ping` không cứu được vì nó chỉ kiểm tra lúc LẤY kết nối khỏi pool, không
    kiểm tra kết nối mà session đang giữ sẵn. Thả kết nối tay cũng không dùng được —
    làm mọi object ORM detached (`DetachedInstanceError`, đã thử và hoàn nguyên).
    Cách còn lại: cứ commit, hỏng thì rollback để SQLAlchemy lấy kết nối mới, rồi nạp
    lại job và commit lần nữa.
    """
    try:
        db.commit()
    except OperationalError:
        logger.warning(
            "Kết nối DB đứt trong lúc chờ — mở lại và commit lần nữa (job %s)", job_id
        )
        # rollback trả kết nối hỏng về pool; lần dùng kế tiếp sẽ mở kết nối mới.
        # Mọi thay đổi chưa commit MẤT theo rollback -> hàm gọi phải đặt lại giá trị
        # trên object mới trả về rồi commit tiếp.
        db.rollback()
    job = db.get(AudioJob, job_id)
    if job is None:
        raise RuntimeError(f"Job {job_id} biến mất")
    return job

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


@dataclass(frozen=True, slots=True)
class PipelinePersistenceTarget:
    """Nguồn đích chung để ghi kết quả agent, không phụ thuộc ORM `AudioJob`."""

    source_type: FactSourceType
    source_id: uuid.UUID
    job_id: uuid.UUID | None = None
    meeting_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if (self.job_id is None) == (self.meeting_id is None):
            raise ValueError("Kết quả agent phải thuộc đúng một audio_job hoặc meeting")

    @classmethod
    def audio_job(cls, job_id: uuid.UUID) -> PipelinePersistenceTarget:
        return cls(
            source_type=FactSourceType.AUDIO_JOB,
            source_id=job_id,
            job_id=job_id,
        )

    @classmethod
    def meeting(cls, meeting_id: uuid.UUID) -> PipelinePersistenceTarget:
        return cls(
            source_type=FactSourceType.MEETING,
            source_id=meeting_id,
            meeting_id=meeting_id,
        )


# ---------------------------------------------------------------------------
# Giai đoạn 1 — voice-to-text
# ---------------------------------------------------------------------------


def transcribe_job(job_id: uuid.UUID, run_id: uuid.UUID | None = None) -> None:
    """R2 → PhoWhisper → diarization → Risk Router → Curator → `transcript_segments`.

    Bước này giờ LÀM SẠCH LUÔN, không chờ tới lúc tóm tắt: transcript người dùng đọc ngay
    sau khi chuyển văn bản phải là bản đã sửa chính tả, và màn duyệt phải có sẵn màu vàng
    (Curator sửa) / đỏ (Curator không sửa được). Bước tóm tắt về sau chỉ còn luồng agent
    (Analyst → Critic → Highlighter), không đụng Curator nữa.

    Chạy lại được: transcript cũ (và mọi tóm tắt dựa trên nó) bị xoá trước khi ghi bản mới —
    để không còn `citations` trỏ vào đoạn đã biến mất.
    """
    _chay_mot_giai_doan(job_id, _transcribe, "STT", run_id=run_id)


def _transcribe(db: Session, job: AudioJob, run_id: uuid.UUID | None = None) -> None:
    if run_id is not None:
        operation_service.check_active(run_id)

    # Hâm Risk Assessor ngay đầu thân job: Curator chạy ở CUỐI chính job này, nên ~30s nạp
    # model 3B chạy song song với PhoWhisper + diarization (vài phút) và biến mất khỏi thời
    # gian chờ. Job xếp hàng rồi bị huỷ trước khi chạy sẽ không tới dòng này -> không đốt GPU.
    prewarm_risk_assessor(str(run_id or job.id))
    # Retranscription deletes old segments, but the confirmed Person profiles are long-lived.
    # Carry their IDs across this brief delete/recreate window so the new diarization labels can
    # be suggested against the same people instead of losing the only ownership anchor.
    prior_person_ids = {
        person_id
        for person_id in db.scalars(
            select(TranscriptSegment.speaker_person_id).where(
                TranscriptSegment.job_id == job.id,
                TranscriptSegment.speaker_person_id.is_not(None),
            )
        )
        if person_id is not None
    }
    prior_person_ids.update(
        person_id
        for person_id in db.scalars(
            select(TranscriptSegment.speaker_suggested_person_id).where(
                TranscriptSegment.job_id == job.id,
                TranscriptSegment.speaker_suggested_person_id.is_not(None),
            )
        )
        if person_id is not None
    )
    job.progress_stage = "đang tải file gốc từ R2"
    db.commit()

    tmp_path = _tai_ve_tam(job.source_object_key)
    job_id = job.id
    try:
        if run_id is not None:
            operation_service.check_active(run_id)
        if run_id is None:
            items, do_dai = _chay_stt(db, job, tmp_path)
        else:
            items, do_dai = _chay_stt(db, job, tmp_path, run_id=run_id)

        # `_chay_stt` có thể đã phải mở lại kết nối (xem commit_hoi_phuc) -> object `job`
        # cũ không còn gắn với session. Lấy bản mới thay vì tin tham chiếu cũ.
        job_moi = db.get(AudioJob, job_id)
        if job_moi is None:
            raise RuntimeError(f"Job {job_id} biến mất giữa chừng")
        job = job_moi

        job.duration_sec = round(do_dai)
        job.progress_stage = "đang lưu transcript"
        db.commit()

        if run_id is not None:
            operation_service.check_active(run_id)

        # Bọc output PHẲNG thành schema chuẩn — job_id = chính job này.
        meeting_json = to_meeting_format(
            items,
            title=job.title,
            job_id=str(job.id),
            total_duration_sec=do_dai,
        )
        tr = parse_transcript(meeting_json, default_title=job.title)

        # LÀM SẠCH TRƯỚC KHI GHI, không phải sau.
        #
        # Đặt Curator ở ĐÂY — trước `_xoa_transcript`/`_ghi_transcript` — chứ không phải sau,
        # vì hai lý do:
        #   1. Lúc này CHƯA có gì được stage, nên `db.commit()` để đẩy nhãn tiến độ ra cho
        #      người dùng thấy là an toàn. Nếu curate sau khi đã stage, mọi commit tiến độ
        #      sẽ commit luôn cả cú tráo transcript, phá vỡ cam kết "bản cũ còn nguyên giá
        #      trị cho tới khi toàn bộ bước nặng thành công".
        #   2. `text_raw` và `text_cleaned` được ghi trong CÙNG một lượt `_ghi_transcript`,
        #      nên không có khoảnh khắc nào transcript tồn tại mà thiếu bản sạch.
        job.progress_stage = "kiểm tra chính tả (AI)"
        db.commit()
        _lam_sach_transcript(tr, job, run_id=run_id)

        job.progress_stage = "đang lưu transcript"
        db.commit()

        # Old transcript/summary stays authoritative during inference. Only stage the swap
        # after all expensive work has succeeded; the outer completion guard commits it.
        _xoa_transcript(db, job)
        _ghi_transcript(db, job, tr)

        # Best-effort only: identity model/storage errors must not turn valid PhoWhisper output
        # into a failed transcription job.
        try:
            from src.services.speaker_identity_service import suggest_identities_for_job

            suggest_identities_for_job(
                db,
                job.user_id,
                job.id,
                tmp_path,
                prior_person_ids=prior_person_ids,
            )
        except Exception:
            logger.warning(
                "Không tạo được gợi ý speaker cho job=%s; transcript vẫn hợp lệ",
                job.id,
                exc_info=True,
            )
    finally:
        os.unlink(tmp_path)


def _chay_stt(
    db: Session,
    job: AudioJob,
    path: str,
    *,
    run_id: uuid.UUID | None = None,
) -> tuple[list[dict], float]:
    """Nhận dạng giọng nói, kèm tách người nói nếu có đủ model.

    Import muộn (trong hàm) chứ không ở đầu file: `diarize_stt` kéo theo sherpa-onnx và
    numpy, mà module này lại được `endpoints/voice.py` import — để ở đầu file thì tiến
    trình web cũng phải nạp cả đống thứ nó không bao giờ dùng.
    """
    from src.services.diarization import models_ready

    settings = get_settings()

    # Modal: STT + diarize đều trên cloud — không cần model sherpa local.
    if settings.stt_backend == "modal":
        from src.services.diarize_stt import diarize_and_transcribe

        job.progress_stage = "nhận dạng giọng nói + tách người nói (Modal GPU+CPU)"
        job.progress_stt = 0
        job.progress_diarize = 0
        db.commit()

        # Tiến độ ghi vào REDIS, không phải Postgres: commit lên Neon mất ~958ms còn
        # Redis ~0,69ms (nhanh hơn ~1383 lần). Trước đây commit thẳng mỗi lần Modal
        # yield (0,4s/lần) khiến file 28 phút mất ~860s CHỈ để chờ DB — nhiều hơn gấp
        # đôi STT thật. Với Redis, 918 lần ghi chỉ tốn ~0,6s nên KHÔNG cần giãn cách:
        # thanh tiến độ mượt hơn mà vẫn rẻ hơn. Xem doc 19 §8.
        moc_ghi = {"t": 0.0, "stt": -1, "diarize": -1}

        def ghi_tien_do_modal(pt: dict[str, int]) -> None:
            if run_id is not None:
                operation_service.check_active(run_id)
            stt = pt.get("stt", 0)
            diar = pt.get("diarize", 0)
            if stt == moc_ghi["stt"] and diar == moc_ghi["diarize"]:
                return
            moc_ghi.update(stt=stt, diarize=diar)
            if job_progress.ghi(job.id, stt, diar):
                return
            # Redis chết -> quay về Postgres, nhưng phải giãn để không tự bóp mình
            # (commit lên Neon ~958ms, Modal yield mỗi 0,4s).
            gio = time.monotonic()
            xong = stt >= 100 and diar >= 100
            if not xong and gio - moc_ghi["t"] < GIAN_CACH_TIEN_DO_S:
                return
            job.progress_stt = stt
            job.progress_diarize = diar
            moc_ghi["t"] = gio
            db.commit()

        # Giữ nguyên session trong lúc chờ Modal — ĐÃ ĐO: kết nối Neon nằm im 400 giây
        # (dài hơn cả thời gian chờ thật) vẫn sống. Bản trước thả kết nối rồi nạp lại
        # để phòng "SSL connection closed", nhưng cách đó làm mọi object ORM detached
        # và sinh ra DetachedInstanceError ở các hàm gọi phía trên — chữa bệnh không có.
        # Lớp phòng thủ thật sự là `pool_recycle` + `pool_pre_ping` trong db/session.py.
        r = diarize_and_transcribe(
            path,
            num_speakers=job.num_speakers,
            hotwords=job.stt_hotwords,
            on_progress=ghi_tien_do_modal,
        )
        # Mốc cuối ghi thẳng Postgres: Redis có TTL và sẽ bị xoá, còn giá trị 100%
        # phải sống cùng job.
        #
        # Dùng commit_hoi_phuc: kết nối vừa nằm im suốt thời gian chờ Modal (đo thật
        # 453 giây) nên có thể đã chết. Nó tự mở lại và trả về `job` còn dùng được;
        # đặt lại giá trị SAU đó vì rollback đã xoá thay đổi chưa kịp commit.
        job.progress_stt = 100
        job.progress_diarize = 100
        job = commit_hoi_phuc(db, job.id)
        job.progress_stt = 100
        job.progress_diarize = 100
        db.commit()
        job_progress.xoa(job.id)
        logger.info(
            "STT xong | audio %.1fs · stt %.1fs (Modal) · diarize %.1fs (Modal) · tổng %.1fs "
            "· song song=%s · %d lượt nói",
            r.audio_duration_s,
            r.stt_s,
            r.diarize_s,
            r.wall_s,
            r.parallel,
            len(r.turns),
        )
        items = [
            {
                "text": t.text,
                "start": t.start,
                "duration": t.duration,
                "speaker_label": t.speaker,
                "confidence": t.confidence,
                "words": t.words,
            }
            for t in r.turns
        ]
        return items, r.audio_duration_s

    if not models_ready():
        # Thiếu model sherpa thì vẫn chạy được, chỉ là không có nhãn người nói.
        logger.warning("Chưa có model diarization — chạy STT thuần, không tách người nói")
        job.progress_stage = "nhận dạng giọng nói (PhoWhisper)"
        db.commit()
        kq = transcribe_audio(path, hotwords=job.stt_hotwords)
        return kq.segments_json(), kq.duration

    from src.services.diarize_stt import diarize_and_transcribe

    nguon = f"máy này ({settings.whisper_device})"
    job.progress_stage = f"nhận dạng giọng nói + tách người nói ({nguon})"
    job.progress_stt = 0
    job.progress_diarize = 0
    db.commit()

    moc_local = {"t": 0.0, "stt": -1, "diarize": -1}

    def ghi_tien_do(pt: dict[str, int]) -> None:
        if run_id is not None:
            operation_service.check_active(run_id)
        # Chỉ được gọi từ luồng chính của diarize_and_transcribe (nó đã gom số từ hai
        # luồng con rồi mới gọi ra) — nên chạm DB ở đây là an toàn.
        # Ghi Redis trước, Postgres chỉ là dự phòng — xem nhánh Modal ở trên.
        stt = pt.get("stt", 0)
        diar = pt.get("diarize", 0)
        if stt == moc_local["stt"] and diar == moc_local["diarize"]:
            return
        moc_local.update(stt=stt, diarize=diar)
        if job_progress.ghi(job.id, stt, diar):
            return
        gio = time.monotonic()
        xong = stt >= 100 and diar >= 100
        if not xong and gio - moc_local["t"] < GIAN_CACH_TIEN_DO_S:
            return
        job.progress_stt = stt
        job.progress_diarize = diar
        moc_local["t"] = gio
        db.commit()

    r = diarize_and_transcribe(
        path,
        num_speakers=job.num_speakers,
        hotwords=job.stt_hotwords,
        on_progress=ghi_tien_do,
    )

    # Cùng lý do nhánh Modal ở trên: STT+diarize file dài (vd 30 phút) khiến session
    # nằm im đủ lâu để Neon đóng kết nối — dùng commit_hoi_phuc thay vì db.commit()
    # thẳng để không mất trắng kết quả vừa xử lý xong (đã gặp thật: SSL connection
    # closed unexpectedly ngay tại đúng chỗ commit này).
    job.progress_stt = 100
    job.progress_diarize = 100
    job = commit_hoi_phuc(db, job.id)
    job.progress_stt = 100
    job.progress_diarize = 100
    db.commit()
    job_progress.xoa(job.id)

    # Ba con số cần để biết bên nào là nút cổ chai khi chạy song song. Ghi mức INFO để
    # hiện thẳng trên terminal worker, không phải đi lục DB.
    logger.info(
        "STT xong | audio %.1fs · stt %.1fs (%s) · diarize %.1fs (CPU) · tổng %.1fs "
        "· song song=%s · %d lượt nói",
        r.audio_duration_s,
        r.stt_s,
        nguon,
        r.diarize_s,
        r.wall_s,
        r.parallel,
        len(r.turns),
    )

    items = [
        {
            "text": t.text,
            "start": t.start,
            "duration": t.duration,
            # Nhãn ẩn danh của sherpa ("speaker_00"). Ánh xạ sang người thật trong hệ
            # thống là việc của bước định danh sau này (§2) — chưa làm.
            "speaker_label": t.speaker,
            "confidence": t.confidence,
            "words": t.words,
        }
        for t in r.turns
    ]
    return items, r.audio_duration_s


def _lam_sach_transcript(tr: Transcript, job: AudioJob, *, run_id: uuid.UUID | None) -> None:
    """Risk Router → DeepSeek Curator trên transcript vừa nhận dạng. KHÔNG BAO GIỜ ném lỗi.

    Bất biến quan trọng nhất của hàm này: **Curator hỏng không được biến một lượt nhận dạng
    THÀNH CÔNG thành job lỗi.** PhoWhisper + diarization là phần đắt nhất và đã chạy xong;
    làm sạch chỉ là lớp cải thiện phía trên. Hỏng thì mọi đoạn giữ nguyên `text_raw` và
    transcript vẫn đọc/sửa được bình thường — đúng như trước khi có Curator.

    (Cùng cam kết với `meeting_finalization_service._curate_meeting_transcript`.)
    """
    if not tr.segments:
        return
    try:
        if run_id is not None:
            operation_service.check_active(run_id)
        curate_segments_sync(
            tr.segments,
            tr.blocks,
            nguon={"source_type": "audio_job", "source_id": str(job.id)},
        )
    except operation_service.OperationCanceled:
        raise  # huỷ là ý người dùng, phải nổi lên để job dừng đúng cách
    except Exception:
        logger.exception(
            "Curator lỗi ở job=%s; transcript giữ nguyên text_raw và vẫn hợp lệ", job.id
        )


def _ket_qua_curator(seg) -> tuple[str | None, str | None]:
    """`(text_cleaned, text_cleaned_by)` để lưu xuống DB cho MỘT đoạn.

    Ba trạng thái, đúng như `services/curator_diff.is_curator_authored` /
    `is_curator_unresolved` đọc ra ở chiều ngược lại:

        không được router chọn      -> (None, None)            -> không tô màu
        Curator sửa được            -> (bản sạch, "curator")   -> VÀNG
        Curator được gọi mà bó tay  -> (bản thô,  "curator")   -> ĐỎ

    Ca thứ ba PHẢI ghi xuống dù chữ không đổi: nếu bỏ qua, đoạn đã tốn một lượt DeepSeek mà
    vẫn còn rủi ro sẽ trông y hệt đoạn chưa bao giờ được xét tới.
    """
    sach = (seg.text_cleaned or "").strip()
    tho = (seg.text_raw or "").strip()
    da_qua_curator = getattr(seg, "curator_status", "") in ("cleaned", "raw_fallback")
    if not sach or not da_qua_curator:
        return (sach if sach and sach != tho else None), None
    return sach, TEXT_CLEANED_BY_CURATOR


def _ghi_transcript(db: Session, job: AudioJob, tr: Transcript) -> None:
    diem = ConfidenceScorer(get_settings())
    for s in tr.segments:
        sach, tac_gia = _ket_qua_curator(s)
        db.add(
            TranscriptSegment(
                job_id=job.id,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                text_raw=s.text_raw,
                text_cleaned=sach,
                text_cleaned_by=tac_gia,
                speaker_label=s.speaker_label,
                speaker_user_id=(uuid.UUID(s.speaker_user_id) if s.speaker_user_id else None),
                confidence=s.confidence,
                needs_review=diem.can_xem_lai(s.confidence),
                words=s.words,
            )
        )
    voice_message = db.scalar(select(Message).where(Message.audio_job_id == job.id))
    if voice_message is not None:
        lines = []
        for segment in tr.segments:
            text = (segment.text_cleaned or segment.text_raw or "").strip()
            if not text:
                continue
            prefix = f"{segment.speaker_label}: " if segment.speaker_label else ""
            lines.append(f"{prefix}{text}")
        voice_message.content = "\n".join(lines) or None
    db.flush()


# ---------------------------------------------------------------------------
# Giai đoạn 2 — tóm tắt bằng 4 agent
# ---------------------------------------------------------------------------


def summarize_job(job_id: uuid.UUID, run_id: uuid.UUID | None = None) -> None:
    """`transcript_segments` (đã có sẵn trong DB) → agent → tóm tắt + sự kiện + trích dẫn + highlight.

    KHÔNG chạy lại STT — đọc transcript từ DB. Nhờ vậy bấm "tóm tắt lại" chỉ tốn tiền LLM,
    không tốn thời gian nạp model PhoWhisper lần nữa.
    """
    _chay_mot_giai_doan(job_id, _summarize, "tóm tắt", run_id=run_id)


def _summarize(db: Session, job: AudioJob, run_id: uuid.UUID | None = None) -> None:
    if run_id is not None:
        operation_service.check_active(run_id)
    tr, id_theo_ma = _transcript_tu_db(db, job)
    if not tr.segments:
        raise RuntimeError("Chưa có transcript — cần chạy voice-to-text trước khi tóm tắt")

    # Curator ĐÃ chạy ở bước nhận dạng (`_transcribe`), nên bỏ qua ở đây — gọi lại là trả
    # tiền LLM lần thứ hai cho cùng một đầu vào, và tệ hơn là chấm điểm router lần nữa trên
    # văn bản đã sạch (lệch hẳn phân bố mà Risk Assessor được train).
    #
    # Nhận biết bằng PROVENANCE chứ không bằng cờ trên job: transcript cũ (nhận dạng trước
    # khi Curator được đưa lên bước này) không có `text_cleaned_by` nào, và vẫn cần được làm
    # sạch — với chúng, Curator chạy ở đây đúng như hành vi cũ.
    da_lam_sach = any(seg.text_cleaned_by for seg in tr.segments)
    job.progress_stage = (
        "tóm tắt nội dung (Analyst)" if da_lam_sach else "làm sạch transcript (Curator)"
    )
    db.commit()

    def bao_tien_do(ten_node: str, _snapshot: dict) -> None:
        if run_id is not None:
            operation_service.check_active(run_id)
        # Fact Extractor chạy song song; không ghi đè nhãn bước của nhánh tóm tắt.
        if ten_node == "fact_extractor":
            return
        job.progress_stage = NHAN_BUOC_KE_TIEP.get(ten_node, ten_node)
        db.commit()

    with agent_user_context(job.user_id):
        payload = asyncio.run(
            run_meeting_pipeline(tr, on_step=bao_tien_do, skip_curator=da_lam_sach)
        )

    if run_id is not None:
        operation_service.check_active(run_id)
        if payload.get("pipeline_error"):
            raise RuntimeError(f"Pipeline dừng giữa chừng: {payload['pipeline_error']}")

    # Preserve the previous valid summary until the replacement is fully computed.
    _xoa_ket_qua_tom_tat(db, job)

    # Curator sửa `tr.segments` TẠI CHỖ, nên sau pipeline `tr` đang giữ bản đã làm sạch.
    # Trước đây bản đó chỉ sống trong RAM để sinh tóm tắt rồi bị vứt — người dùng vẫn
    # đọc transcript thô đầy lỗi ("họp" -> "học"...) dù đã trả tiền LLM cho việc làm
    # sạch. Ghi xuống `text_cleaned`; `text_raw` giữ nguyên để còn đối chiếu.
    _ghi_text_cleaned(db, tr, id_theo_ma)

    # Fact Extractor chạy song song: Analyst/Critic hỏng vẫn phải giữ sự kiện đã trích.
    # Commit trước khi raise — nếu không, `_chay_mot_giai_doan` rollback nuốt hết.
    _ghi_ket_qua(
        db,
        PipelinePersistenceTarget.audio_job(job.id),
        tr,
        id_theo_ma,
        payload,
    )
    if payload.get("pipeline_error"):
        db.commit()
        raise RuntimeError(f"Pipeline dừng giữa chừng: {payload['pipeline_error']}")


def _ghi_text_cleaned(db: Session, tr: Transcript, id_theo_ma: dict[str, uuid.UUID]) -> None:
    """Lưu bản Curator đã làm sạch vào `transcript_segments.text_cleaned`.

    Chỉ ghi khi khác `text_raw` — Curator để nguyên đoạn nào thì cột này vẫn trống, và
    `TranscriptSegment` đọc ra sẽ tự rơi về `text_raw` (xem `formatting.Segment.text`).
    """
    so_ghi = 0
    for seg in tr.segments:
        sach = (seg.text_cleaned or "").strip()
        if not sach:
            continue
        # Đoạn ĐÃ qua router sang DeepSeek nhưng bản trả về y hệt bản thô (hoặc guard từ
        # chối) vẫn phải ghi xuống, dù không có chữ nào đổi. Bỏ qua như trước thì đoạn đó
        # trông y hệt đoạn CHƯA BAO GIỜ được xét — mất hẳn thông tin "đã trả tiền cho một
        # lượt DeepSeek mà rủi ro vẫn còn", tức là mất luôn màu ĐỎ của nó trên màn duyệt.
        da_qua_curator = seg.curator_status in ("cleaned", "raw_fallback")
        if sach == (seg.text_raw or "").strip() and not da_qua_curator:
            continue
        row_id = id_theo_ma.get(seg.id)
        if row_id is None:
            continue
        row = db.get(TranscriptSegment, row_id)
        if row is None:
            continue
        row.text_cleaned = sach
        # Ghi rõ TÁC GIẢ. Thiếu dòng này thì bản sạch của Curator và bản người dùng tự gõ
        # trông y hệt nhau ở tầng dưới, và UI sẽ tô vàng cả hai thành "Curator sửa".
        row.text_cleaned_by = TEXT_CLEANED_BY_CURATOR
        if sach != (row.text_raw or "").strip():
            so_ghi += 1
    db.flush()
    logger.info("Ghi text_cleaned | %d/%d đoạn được Curator sửa", so_ghi, len(tr.segments))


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
    # `text_raw` và `text_cleaned` đi RIÊNG, không gộp thành một trường "text".
    # Gộp lại (hành vi cũ) gây ba hậu quả: (1) chạy tóm tắt lại là đưa bản ĐÃ SẠCH vào
    # Curator như thể nó là bản thô — làm sạch chồng làm sạch; (2) Risk Assessor được
    # chấm trên đầu vào không phải PhoWhisper RAW, tức lệch phân bố đã train; (3) không
    # còn căn được RAW ↔ CLEANED để biết chữ nào Curator đã sửa.
    # `confidence`/`words` cũng phải đi kèm: router lấy confidence làm đầu vào, còn
    # `words` là nguồn duy nhất của mốc thời gian từng từ khi tô màu.
    items = [
        {
            "text": r.text_raw or "",
            "text_cleaned": r.text_cleaned or "",
            "start": r.start_ms / 1000,
            "duration": (r.end_ms - r.start_ms) / 1000,
            "speaker_label": r.speaker_label,
            "speaker_user_id": str(r.speaker_user_id) if r.speaker_user_id else None,
            "confidence": r.confidence,
            "words": r.words,
            "text_cleaned_by": r.text_cleaned_by,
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
    target: PipelinePersistenceTarget,
    tr: Transcript,
    id_theo_ma: dict[str, uuid.UUID],
    payload: dict,
) -> None:
    """Ghi summary_items / facts / citations / audio_highlights.

    `flush()` sau khi thêm summary_items và facts (không flush từng dòng) để lấy UUID thật
    do DB sinh, dùng làm `citations.claim_id` ở vòng sau. Citations của fact ghi SAU flush
    — `claim_id` đa hình, không có FK, nên không flush thì citation trỏ vào UUID chưa tồn tại.
    """
    seg_theo_ma = {s.id: s for s in tr.segments}

    summary = payload.get("summary")
    if summary:
        if target.job_id is not None:
            job = db.get(AudioJob, target.job_id)
            if job is not None:
                job.summary_text = summary.get("overview")
        diem_theo_noi_dung = {c["content"]: c for c in payload.get("critique", [])}

        item_rows: list[tuple[dict, SummaryItem]] = []
        for i, item in enumerate(summary["items"]):
            diem = diem_theo_noi_dung.get(item["content"])
            row = SummaryItem(
                job_id=target.job_id,
                meeting_id=target.meeting_id,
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
                _ghi_citation(
                    db,
                    claim_type=ClaimType.SUMMARY_ITEM,
                    claim_id=row.id,
                    evidence=e,
                    id_theo_ma=id_theo_ma,
                    seg_theo_ma=seg_theo_ma,
                )

    fact_rows = _ghi_facts(db, target, payload.get("facts") or [])
    db.flush()
    for fact_dict, row in fact_rows:
        for e in fact_dict.get("evidence") or []:
            _ghi_citation(
                db,
                claim_type=ClaimType.FACT,
                claim_id=row.id,
                evidence=e,
                id_theo_ma=id_theo_ma,
                seg_theo_ma=seg_theo_ma,
            )
    if fact_rows:
        from src.services.embedding import gan_embedding_facts

        gan_embedding_facts(db, [row for _, row in fact_rows])

    if target.job_id is not None:
        for i, h in enumerate(payload.get("highlights", [])):
            db.add(
                AudioHighlight(
                    job_id=target.job_id,
                    order_index=i,
                    start_ms=h["start_ms"],
                    end_ms=h["end_ms"],
                    label=h["label"],
                )
            )


def _ghi_facts(
    db: Session,
    target: PipelinePersistenceTarget,
    facts: list[dict],
) -> list[tuple[dict, Fact]]:
    """Thêm dòng `facts` (chưa citation). `owner_user_id` để NULL — không map tên sang user."""
    conversation_id = None
    if target.job_id is not None:
        conversation_id = db.scalar(
            select(Message.conversation_id).where(Message.audio_job_id == target.job_id)
        )
    rows: list[tuple[dict, Fact]] = []
    for f in facts:
        content = (f.get("content") or "").strip()
        if not content:
            continue
        try:
            loai = FactType(f["type"])
        except (KeyError, ValueError):
            continue
        row = Fact(
            type=loai,
            content=content,
            owner_user_id=None,
            due_date=_parse_due(f.get("due_date")),
            # confidence/needs_review/review_fields do FactValidator tính (Tier 1 + Tier 2,
            # xem fact_extractor.py). Ghi thẳng từ dict, không tự suy luận lại ở đây — tầng
            # ghi DB không phải chỗ quyết định "cần duyệt hay không"/"đáng tin bao nhiêu".
            confidence=float(f.get("confidence", 1.0)),
            source_type=target.source_type.value,
            source_id=target.source_id,
            conversation_id=conversation_id,
            needs_review=bool(f.get("needs_review")),
            review_fields=list(f.get("review_fields") or []),
        )
        db.add(row)
        rows.append((f, row))
    return rows


def _ghi_citation(
    db: Session,
    *,
    claim_type: ClaimType,
    claim_id: uuid.UUID,
    evidence: dict,
    id_theo_ma: dict[str, uuid.UUID],
    seg_theo_ma: dict,
) -> None:
    seg_id = id_theo_ma.get(evidence["segment_id"])
    seg = seg_theo_ma.get(evidence["segment_id"])
    if seg_id is None or seg is None:
        return
    db.add(
        Citation(
            claim_type=claim_type,
            claim_id=claim_id,
            source_type=CitationSourceType.TRANSCRIPT_SEGMENT,
            source_id=seg_id,
            quote=evidence["quote"],
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
        )
    )


def _parse_due(raw: object) -> date | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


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
        if job is not None and van_on:
            # Giữ trạng thái processing xuyên suốt hai giai đoạn. Nếu để DONE giữa STT
            # và summary, frontend có thể dừng poll đúng khe này và không thấy tóm tắt.
            job.status = AudioJobStatus.PROCESSING
            job.progress_stage = "đang chuẩn bị tóm tắt"
            db.commit()
    finally:
        db.close()

    if van_on:
        summarize_job(job_id)


# ---------------------------------------------------------------------------
# Khung chạy chung: mở/đóng session, đặt status, nuốt lỗi thành `status=error`
# ---------------------------------------------------------------------------


# ĐÃ GỠ: `danh_dau_job_mo_coi()`
#
# Hàm cũ dọn mọi job `processing` mỗi lần server khởi động, dựa trên suy luận "BackgroundTasks
# chạy trong tiến trình web nên web vừa bật thì `processing` chắc chắn là rác".
#
# Suy luận đó CHẾT theo BackgroundTasks. Giờ worker là tiến trình riêng: restart web trong khi
# worker vẫn đang chạy job là chuyện bình thường. Giữ lại hàm này thì mỗi lần `uvicorn --reload`
# nhảy sẽ đánh dấu lỗi đúng những job đang chạy tốt.
#
# Thay bằng `services/job_status_service.py:doi_chieu_voi_rq()` — hỏi Redis xem job còn sống
# thật không, thay vì suy đoán từ thời điểm khởi động.


def _chay_mot_giai_doan(
    job_id: uuid.UUID,
    ham: Callable[[Session, AudioJob, uuid.UUID | None], None],
    ten: str,
    *,
    run_id: uuid.UUID | None = None,
) -> None:
    db = SessionLocal()
    try:
        job = db.get(AudioJob, job_id)
        if job is None:
            logger.error("Không tìm thấy audio_job %s", job_id)
            return

        if run_id is not None:
            operation_service.mark_running(run_id)

        # KHÔNG chặn `status == PROCESSING` ở đây nữa. Endpoint đã đặt `processing` ngay
        # lúc bỏ vào hàng đợi (để giao diện biết là đang xếp hàng), nên nếu chặn thì worker
        # sẽ từ chối đúng job mà chính nó vừa được giao. Việc chống bấm hai lần chuyển hẳn
        # lên endpoint — nơi biết được job đã nằm trong hàng đợi hay chưa.
        job.status = AudioJobStatus.PROCESSING
        job.error_message = None
        db.commit()

        with operation_service.operation_context(run_id):
            ham(db, job, run_id)

        # `ham` có thể đã mở lại kết nối giữa chừng (bước STT chờ Modal nhiều phút,
        # xem commit_hoi_phuc) -> nạp lại job thay vì dùng tham chiếu cũ.
        job = db.get(AudioJob, job_id)
        if job is None:
            logger.error("audio_job %s biến mất sau bước %s", job_id, ten)
            return

        if run_id is not None:
            with operation_service.completion_guard(run_id):
                job.status = AudioJobStatus.DONE
                job.progress_stage = None
                job.progress_stt = None
                job.progress_diarize = None
                job.completed_at = datetime.now(UTC)
                db.commit()
                operation_service.mark_succeeded(run_id)
        else:
            job.status = AudioJobStatus.DONE
            job.progress_stage = None
            job.progress_stt = None
            job.progress_diarize = None
            job.completed_at = datetime.now(UTC)
            db.commit()

        # Tóm tắt xong gần như luôn kéo theo người dùng mở chat hỏi về file vừa xử lý.
        # Đánh thức container QueryRewriter ngay từ đây để họ không phải chờ cold start
        # (~30-60s nạp Qwen 7B). Không chặn, không ném lỗi — xem `prewarm_modal`.
        # from src.services.modal_query_rewriter import prewarm_modal
        #
        # prewarm_modal(f"xong audio_job {job_id}")

    except operation_service.OperationCanceled:
        db.rollback()
        logger.info(
            "STALE_RESULT_DISCARDED operation_run_id=%s operation_type=%s source_id=%s",
            run_id,
            ten,
            job_id,
        )
    except Exception as exc:
        db.rollback()
        logger.exception("Bước %s của audio_job %s thất bại", ten, job_id)

        # Còn lượt thử lại thì NÉM LẠI lỗi cho RQ tự enqueue lần nữa, và CHƯA ghi `error`.
        # Nuốt lỗi ở đây (như bản cũ) khiến RQ tưởng job thành công -> `Retry` vô tác dụng.
        # Chưa ghi `error` để người dùng không thấy màn hình nhấp nháy lỗi rồi lại chạy tiếp;
        # trạng thái giữ nguyên `processing` suốt các lần thử, đúng với thực tế.
        if _con_luot_thu_lai():
            raise

        if run_id is not None:
            operation_service.mark_failed(run_id)

        job = db.get(AudioJob, job_id)
        if job is not None:
            job.status = AudioJobStatus.ERROR
            job.error_message = f"[{ten}] {exc}"[:2000]
            job.progress_stage = None
            db.commit()
    finally:
        db.close()


def _con_luot_thu_lai() -> bool:
    """Job RQ hiện tại còn lượt retry không. Chạy ngoài RQ (script CLI) thì luôn là không."""
    rq_job = get_current_job()
    return rq_job is not None and (rq_job.retries_left or 0) > 0


def _tai_ve_tam(object_key: str) -> str:
    """Tải file từ R2 xuống một file tạm trên đĩa — `transcribe_audio()` cần path thật.

    Có log thời gian: bước này trước đây hoàn toàn không đo, mà file họp 20MB tải từ
    R2 có thể mất hàng phút tuỳ đường truyền — đủ lớn để lẫn vào "sao chạy lâu thế".
    """
    storage = get_storage_service()
    t0 = time.perf_counter()
    try:
        raw = storage.download_file(object_key)
    except StorageError as exc:
        raise RuntimeError(f"Không tải được file gốc từ R2 ({object_key})") from exc
    t_tai = time.perf_counter() - t0

    suffix = Path(object_key).suffix or ".mp3"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(raw)
        mb = len(raw) / 1024 / 1024
        logger.info(
            "Tải R2 xong | %.1f MB · %.1fs · %.2f MB/s",
            mb,
            t_tai,
            mb / t_tai if t_tai > 0 else 0.0,
        )
        return f.name


# ---------------------------------------------------------------------------
# Dọn kết quả cũ trước khi chạy lại
# ---------------------------------------------------------------------------
# `citations.claim_id`/`source_id` cố ý KHÔNG có FK (đa hình — xem `db/enums.py`), nên DB
# không tự xoá giúp. Phải xoá tay, và phải xoá TRƯỚC dòng mà chúng trỏ tới.


def _xoa_ket_qua_tom_tat(db: Session, job: AudioJob) -> None:
    """Xoá tóm tắt + sự kiện của job trước khi chạy lại.

    `citations.claim_id` không có FK (đa hình) nên phải xoá citation TRƯỚC fact/summary_item.
    """
    ma_fact = select(Fact.id).where(
        Fact.source_type == FactSourceType.AUDIO_JOB.value,
        Fact.source_id == job.id,
    )
    db.execute(
        delete(Citation).where(
            Citation.claim_type == ClaimType.FACT,
            Citation.claim_id.in_(ma_fact),
        )
    )
    db.execute(
        delete(Fact).where(
            Fact.source_type == FactSourceType.AUDIO_JOB.value,
            Fact.source_id == job.id,
        )
    )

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
    # Bypass chỉ có giá trị với transcript người dùng đã xem. Chạy STT lại tạo transcript
    # mới nên phải yêu cầu quyết định mới, không được kế thừa chấp thuận cũ.
    job.stt_confidence_bypassed = False
    ma_doan = select(TranscriptSegment.id).where(TranscriptSegment.job_id == job.id)
    db.execute(
        delete(Citation).where(
            Citation.source_type == CitationSourceType.TRANSCRIPT_SEGMENT,
            Citation.source_id.in_(ma_doan),
        )
    )
    db.execute(delete(TranscriptSegment).where(TranscriptSegment.job_id == job.id))
    voice_message = db.scalar(select(Message).where(Message.audio_job_id == job.id))
    if voice_message is not None:
        voice_message.content = None
    db.flush()
