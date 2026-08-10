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

    # (3) NHỊP TIM: job nói đang chạy, nhưng worker giữ nó đã biến mất khỏi Redis.
    # Đây là trường hợp SIGKILL/OOM — RQ chưa kịp đánh dấu failed, chỉ có nhịp tim
    # của worker hết hạn mới tố giác được.
    if trang_thai == JobStatus.STARTED and rq_job.worker_name:
        if not _worker_con_song(rq_job.worker_name):
            return "Worker xử lý job đã tắt giữa chừng (bị kill hoặc hết RAM). Bấm chạy lại."

    if trang_thai in CON_SONG:
        return None

    return f"Trạng thái job nền không xác định: {trang_thai}"


def _worker_con_song(worker_name: str) -> bool:
    """Worker còn ghi nhịp tim vào Redis hay không."""
    return any(w.name == worker_name for w in Worker.all(connection=get_redis()))
