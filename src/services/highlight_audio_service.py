"""Cắt-ghép các đoạn highlight từ file audio gốc thành một bản tóm tắt bằng giọng nói.

Đây là bước còn thiếu của mục 5.1 (CLAUDE.md): "Tóm tắt dạng giọng nói — KHÔNG dùng TTS
tổng hợp giọng mới, mà cắt trực tiếp các đoạn audio quan trọng từ file gốc". Trước đây
`audio_highlights` chỉ lưu mốc thời gian, `audio_jobs.highlight_object_key` luôn NULL.

Luồng: R2 (file gốc) → đĩa tạm → ffmpeg cắt+ghép → upload lại R2 → ghi `highlight_object_key`.

Vì sao không dùng LLM/TTS: cắt từ file gốc giữ đúng giọng người nói thật, chi phí bằng 0
(ffmpeg chạy local trên worker), và không có rủi ro bịa nội dung.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

logger = logging.getLogger(__name__)

# Đệm hai đầu mỗi đoạn: LLM chọn mốc theo câu chữ trong transcript, mà mốc từ STT thường
# bám sát âm đầu/cuối. Không đệm thì nghe bị cụt đầu câu.
PAD_TRUOC_S = 0.35
PAD_SAU_S = 0.45

# Ghép hai đoạn liền nhau nếu khoảng cách nhỏ hơn ngưỡng này — nghe liền mạch hơn là
# cắt rời rồi nối lại đúng chỗ đó.
GOP_KHI_CACH_DUOI_S = 1.5

MIN_DOAN_S = 0.8  # đoạn ngắn hơn nghe như tiếng nhiễu, bỏ
MAX_TONG_S = 600.0  # trần 10 phút cho bản highlight


class HighlightAudioError(RuntimeError):
    """Không tạo được file highlight."""


@dataclass(frozen=True)
class DoanCat:
    start_s: float
    end_s: float

    @property
    def duration_s(self) -> float:
        return max(0.0, self.end_s - self.start_s)


def tim_ffmpeg() -> str:
    """Đường dẫn ffmpeg — ưu tiên PATH, lùi về binary kèm theo `imageio-ffmpeg`.

    Worker deploy (Render) không chắc có ffmpeg hệ thống, nên `imageio-ffmpeg` được khai
    báo trong requirements để luôn có sẵn một bản dùng được.
    """
    duong_dan = shutil.which("ffmpeg")
    if duong_dan:
        return duong_dan
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001
        raise HighlightAudioError(
            "Không tìm thấy ffmpeg. Cài gói `imageio-ffmpeg` hoặc ffmpeg hệ thống."
        ) from exc


def chuan_bi_doan(
    highlights: list[tuple[int, int]],
    *,
    tong_thoi_luong_s: float | None = None,
) -> list[DoanCat]:
    """Sắp xếp, đệm, gộp và cắt bớt danh sách mốc thời gian (ms) thành đoạn cắt.

    Nhận `(start_ms, end_ms)` để không phụ thuộc model DB — dễ test và dùng lại.
    """
    doan: list[DoanCat] = []
    for start_ms, end_ms in highlights:
        start_s = max(0.0, start_ms / 1000.0 - PAD_TRUOC_S)
        end_s = end_ms / 1000.0 + PAD_SAU_S
        if tong_thoi_luong_s is not None:
            end_s = min(end_s, tong_thoi_luong_s)
        if end_s - start_s >= MIN_DOAN_S:
            doan.append(DoanCat(start_s, end_s))

    if not doan:
        return []

    doan.sort(key=lambda d: d.start_s)
    gop: list[DoanCat] = [doan[0]]
    for d in doan[1:]:
        cuoi = gop[-1]
        if d.start_s - cuoi.end_s <= GOP_KHI_CACH_DUOI_S:
            gop[-1] = DoanCat(cuoi.start_s, max(cuoi.end_s, d.end_s))
        else:
            gop.append(d)

    # Cắt bớt nếu vượt trần, giữ theo thứ tự thời gian (không cắt giữa đoạn).
    ket_qua: list[DoanCat] = []
    tong = 0.0
    for d in gop:
        if tong + d.duration_s > MAX_TONG_S:
            break
        ket_qua.append(d)
        tong += d.duration_s
    return ket_qua or gop[:1]


def _lenh_ffmpeg(doan: list[DoanCat], nguon: Path, dich: Path) -> list[str]:
    """Cắt + ghép trong MỘT lần chạy ffmpeg (một lần đọc, một lần ghi).

    Trả về list argv thay vì chuỗi shell: tên file có dấu cách/ký tự lạ vẫn an toàn,
    không cần shell=True.
    """
    parts = []
    nhan = []
    for i, d in enumerate(doan):
        parts.append(
            f"[0:a]atrim=start={d.start_s:.3f}:end={d.end_s:.3f},"
            f"asetpts=PTS-STARTPTS[a{i}]"
        )
        nhan.append(f"[a{i}]")
    fil = ";".join(parts) + f";{''.join(nhan)}concat=n={len(doan)}:v=0:a=1[out]"
    return [
        tim_ffmpeg(),
        "-nostdin",
        "-y",
        "-i",
        str(nguon),
        "-filter_complex",
        fil,
        "-map",
        "[out]",
        "-c:a",
        "libmp3lame",
        "-q:a",
        "5",
        str(dich),
    ]


def cat_highlight_bytes(
    audio_goc: bytes,
    highlights: list[tuple[int, int]],
    *,
    duoi_nguon: str = ".mp3",
    tong_thoi_luong_s: float | None = None,
    timeout_s: int = 600,
) -> bytes | None:
    """Cắt-ghép highlight từ bytes audio gốc. Trả `None` nếu không có đoạn hợp lệ."""
    doan = chuan_bi_doan(highlights, tong_thoi_luong_s=tong_thoi_luong_s)
    if not doan:
        return None

    with tempfile.TemporaryDirectory(prefix="highlight_") as tmp:
        thu_muc = Path(tmp)
        nguon = thu_muc / f"goc{duoi_nguon}"
        dich = thu_muc / "highlight.mp3"
        nguon.write_bytes(audio_goc)

        lenh = _lenh_ffmpeg(doan, nguon, dich)
        try:
            ket_qua = subprocess.run(  # noqa: S603 - argv cố định, không qua shell
                lenh,
                capture_output=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise HighlightAudioError(
                f"ffmpeg quá {timeout_s}s khi cắt highlight"
            ) from exc

        if ket_qua.returncode != 0 or not dich.is_file():
            loi = (ket_qua.stderr or b"").decode("utf-8", "replace")[-500:]
            raise HighlightAudioError(f"ffmpeg lỗi (mã {ket_qua.returncode}): {loi}")
        return dich.read_bytes()


def tao_highlight_cho_job(db, job) -> str | None:
    """Tạo file highlight cho một `AudioJob` và ghi `highlight_object_key`.

    Trả về object key, hoặc `None` nếu job chưa có highlight nào.

    KHÔNG raise ra ngoài khi ffmpeg hỏng: bản tóm tắt giọng nói là phần bổ trợ, không
    đáng để làm hỏng cả job đã tóm tắt xong. Lỗi được log lại để điều tra.
    """
    from sqlalchemy import select

    from src.db.models.audio import AudioHighlight
    from src.services.storage_service import get_storage_service

    moc = list(
        db.execute(
            select(AudioHighlight.start_ms, AudioHighlight.end_ms)
            .where(AudioHighlight.job_id == job.id)
            .order_by(AudioHighlight.order_index)
        )
    )
    if not moc:
        return None

    storage = get_storage_service()
    try:
        audio_goc = storage.download_file(job.source_object_key)
    except Exception:  # noqa: BLE001
        logger.exception("Không tải được audio gốc để cắt highlight (job %s)", job.id)
        return None

    duoi = Path(job.source_object_key).suffix or ".mp3"
    try:
        du_lieu = cat_highlight_bytes(
            audio_goc,
            [(int(s), int(e)) for s, e in moc],
            duoi_nguon=duoi,
            tong_thoi_luong_s=(
                float(job.duration_sec) if getattr(job, "duration_sec", None) else None
            ),
        )
    except HighlightAudioError:
        logger.exception("Cắt highlight thất bại (job %s)", job.id)
        return None
    if not du_lieu:
        return None

    key = f"highlights/{job.id}/{uuid.uuid4().hex}.mp3"
    try:
        storage.upload_file(
            file_obj=BytesIO(du_lieu),
            object_key=key,
            content_type="audio/mpeg",
        )
    except Exception:  # noqa: BLE001
        logger.exception("Upload highlight lên R2 thất bại (job %s)", job.id)
        return None

    job.highlight_object_key = key
    db.flush()
    logger.info(
        "Đã tạo highlight cho job %s: %d đoạn, %.1f KB",
        job.id,
        len(moc),
        len(du_lieu) / 1024,
    )
    return key
