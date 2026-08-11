"""Đối chiếu `audio_jobs.status` (Postgres) với hàng đợi RQ (Redis).

VẤN ĐỀ NÀY GIẢI QUYẾT — và vì sao RQ một mình không đủ

Chuyển sang RQ đã sửa được "job chết theo tiến trình web". Nhưng nó KHÔNG sửa được cái sau:

    worker bị SIGKILL / OOM giữa lúc chạy
        -> code trong worker không chạy tiếp dòng nào (kể cả `finally`)
        -> `audio_jobs.status` nằm nguyên ở `processing`
        -> giao diện quay vòng vô tận, nút bấm bị khoá

Y hệt con bug thời `BackgroundTasks`. Khác duy nhất: giờ Redis CÓ BIẾT job đó đã chết —
chỉ là không ai nói cho Postgres. Module này làm đúng việc đó.

CƠ CHẾ NHỊP TIM (thứ trước đây hoàn toàn thiếu)

Trước đây `status='processing'` là một bit tĩnh, ghi một lần rồi thôi. Không thể phân biệt
"đang chạy hợp lệ 20 phút" với "chết cách đây 20 phút" — hai trường hợp nhìn giống hệt nhau.

RQ cho hai nguồn tin để phân biệt:

1. `job.get_status()` — RQ tự đánh dấu `failed`/`stopped`/`canceled` khi bắt được lỗi.
2. `job.worker_name` + danh sách worker đang sống — worker ghi nhịp tim vào Redis kèm TTL.
   Worker chết là key hết hạn và biến mất khỏi `Worker.all()`. **Đây mới là nhịp tim thật**,
   và nó phát hiện nhanh hơn hẳn cách chờ `job_timeout` (2 tiếng) hết hạn.

KHI NÀO ĐƯỢC GỌI: mỗi lần đọc job (`voice_service.get_job` / `list_jobs`), nhưng CHỈ với job
đang `processing` — số này luôn rất nhỏ. Không có vòng lặp quét định kỳ nào cả: sửa lúc đọc
thì đúng lúc có người cần biết, và không cần thêm tiến trình nào để trông.
"""

from __future__ import annotations

import logging

from redis.exceptions import RedisError
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from rq.worker import Worker
from sqlalchemy.orm import Session

from src.db.enums import AudioJobStatus
from src.db.models import AudioJob
from src.queue import get_redis

logger = logging.getLogger(__name__)

# Trạng thái RQ nghĩa là "còn sống, cứ để yên".
# `created` cũng nằm đây: job vừa tạo, chưa kịp vào queue — đừng vội kết luận nó chết.
CON_SONG = {
    JobStatus.QUEUED,
    JobStatus.STARTED,
    JobStatus.DEFERRED,
    JobStatus.SCHEDULED,
    JobStatus.CREATED,
}


def doi_chieu_voi_rq(db: Session, job: AudioJob) -> AudioJob:
    """Nếu `job` kẹt ở `processing` mà job RQ đã chết thì sửa thành `error`. Trả lại chính `job`.

    An toàn để gọi thoải mái: không phải `processing` thì trả về ngay, và Redis hỏng thì
    KHÔNG đổi gì (thà để nguyên `processing` còn hơn báo lỗi oan một job đang chạy thật).
    """
    if job.status != AudioJobStatus.PROCESSING:
        return job

    # Chạy bằng scripts/process_audio_jobs.py thì không qua Redis -> không có gì để đối chiếu.
    if not job.rq_job_id:
        return job

    try:
        ly_do = _ly_do_da_chet(job.rq_job_id)
    except RedisError:
        # Mất Redis là sự cố hạ tầng, không phải bằng chứng job chết.
        logger.warning("Không kết nối được Redis để đối chiếu job %s", job.id)
        return job

    if ly_do is None:
        return job

    job.status = AudioJobStatus.ERROR
    job.error_message = ly_do
    job.progress_stage = None
    db.commit()
    logger.warning("Job %s kẹt ở processing nhưng đã chết: %s", job.id, ly_do)
    return job


def _ly_do_da_chet(rq_job_id: str) -> str | None:
    """Trả về lý do job đã chết, hoặc `None` nếu nó còn sống.

    Ba trường hợp chết, xếp theo độ tin cậy giảm dần.
    """
    try:
        rq_job = Job.fetch(rq_job_id, connection=get_redis())
    except NoSuchJobError:
        # Job biến mất khỏi Redis: hết `result_ttl`, hoặc Redis bị xoá/restart mất dữ liệu.
        # Không còn cách nào biết nó xong hay chết -> phải coi là chết, vì để `processing`
        # thì người dùng bị khoá vĩnh viễn, còn báo lỗi thì họ bấm chạy lại được.
        return "Không còn thông tin job trong hàng đợi (Redis đã xoá hoặc restart). Bấm chạy lại."

    trang_thai = rq_job.get_status()

    # (1) RQ tự biết job hỏng — chắc chắn nhất.
    if trang_thai in (JobStatus.FAILED, JobStatus.STOPPED, JobStatus.CANCELED):
        loi = (rq_job.exc_info or "").strip().splitlines()
        chi_tiet = loi[-1] if loi else str(trang_thai)
        return f"Job nền dừng ({trang_thai}): {chi_tiet}"[:2000]

    # (2) RQ báo xong nhưng DB vẫn `processing` -> worker chết đúng lúc sắp ghi kết quả.
    if trang_thai == JobStatus.FINISHED:
        return "Job nền kết thúc nhưng chưa ghi được kết quả. Bấm chạy lại."

    # (3) NHỊP TIM — TẠM VÔ HIỆU HOÁ, xem `_worker_con_song()` bên dưới.
    if trang_thai in CON_SONG:
        return None

    return f"Trạng thái job nền không xác định: {trang_thai}"


def _worker_con_song(worker_name: str) -> bool:
    """Worker còn ghi nhịp tim vào Redis hay không.

    HIỆN KHÔNG DÙNG ĐỂ KẾT LUẬN JOB ĐÃ CHẾT — và đây là lý do.

    Ý tưởng ban đầu: worker bị SIGKILL thì key `rq:worker:<name>` hết hạn và biến mất khỏi
    `Worker.all()`, nhờ đó phát hiện job chết trong ~90s thay vì chờ hết `job_timeout` (2h).
    Bài test giết worker bằng SIGKILL đã chạy đúng như vậy.

    NHƯNG quan sát được trên máy thật: worker ĐANG CHẠY BÌNH THƯỜNG mà key của nó vẫn hết
    hạn — tên còn trong set `rq:workers:<queue>` nhưng hash `rq:worker:<name>` thì không còn,
    nên `Worker.all()` lọc nó ra và trả về rỗng. Luồng nhịp tim trong `WorkerCoNhipTim`
    (scripts/rq_worker.py) chưa refresh được như thiết kế; chưa tìm ra nguyên nhân gốc.

    Hệ quả nếu vẫn dùng: job đang chạy tốt bị đánh dấu `error` giữa chừng — TỆ HƠN hẳn con
    bug ban đầu (job kẹt `processing`), vì nó phá ngang việc đang chạy đúng.

    Nguyên tắc chọn hướng sai: thà để job kẹt lâu hơn rồi người dùng bấm lại, còn hơn giết
    nhầm việc đang chạy. Nên tạm bỏ tín hiệu này; phát hiện job chết giờ dựa vào trạng thái
    RQ (failed/stopped/canceled/không còn trong Redis) — chậm hơn nhưng không bao giờ sai
    theo chiều nguy hiểm. Bật lại khi đã sửa được nhịp tim và đo lại trên máy thật.
    """
    return any(w.name == worker_name for w in Worker.all(connection=get_redis()))
