"""Tiến độ job trong Redis thay vì Postgres.

Vì sao: một `db.commit()` lên Neon mất ~958ms, còn ghi Redis mất ~0,69ms —
**nhanh hơn ~1383 lần** (đo thật, xem `docs/architecture/19-toi-uu-toc-do-stt.md` §8).

Trước đây callback tiến độ commit thẳng vào Postgres mỗi lần Modal yield (0,4s/lần),
khiến file 28 phút mất ~860s CHỈ để chờ DB — nhiều hơn gấp đôi thời gian STT thật.
Với Redis, cùng 918 lần ghi chỉ tốn ~0,6s, nên không cần giãn cách nữa: thanh tiến
độ mượt hơn *và* rẻ hơn.

Tiến độ là dữ liệu **tạm thời** (chỉ có ý nghĩa lúc job đang chạy) nên hợp với Redis
có TTL, không cần bền vững qua restart. Cột `progress_stt`/`progress_diarize` trong
Postgres vẫn giữ để làm dự phòng khi Redis chết, và để ghi mốc cuối 100%.
"""

from __future__ import annotations

import logging
import uuid

from src.queue import get_redis

logger = logging.getLogger(__name__)

# Tiến độ chỉ có ý nghĩa lúc job chạy. TTL 6 giờ: dài hơn mọi job thực tế
# (file 4 giờ audio cũng chỉ mất ~1 giờ), nhưng vẫn tự dọn nếu worker chết giữa chừng.
TTL_S = 6 * 3600


def _khoa(job_id: uuid.UUID | str) -> str:
    return f"p034:job:tiendo:{job_id}"


def ghi(job_id: uuid.UUID | str, stt: int, diarize: int) -> bool:
    """Ghi tiến độ vào Redis. Trả về False nếu Redis chết (gọi phải tự lo dự phòng).

    Dùng pipeline để hset + expire đi trong MỘT vòng mạng.
    """
    try:
        pipe = get_redis().pipeline()
        pipe.hset(_khoa(job_id), mapping={"stt": int(stt), "diarize": int(diarize)})
        pipe.expire(_khoa(job_id), TTL_S)
        pipe.execute()
        return True
    except Exception:
        # Không để lỗi Redis làm hỏng job — tiến độ chỉ là thứ hiển thị.
        logger.warning("Không ghi được tiến độ vào Redis", exc_info=True)
        return False


def doc(job_id: uuid.UUID | str) -> tuple[int, int] | None:
    """Đọc (stt, diarize) từ Redis. None = không có/Redis chết → dùng giá trị DB."""
    try:
        d = get_redis().hgetall(_khoa(job_id))
    except Exception:
        logger.warning("Không đọc được tiến độ từ Redis", exc_info=True)
        return None
    if not d:
        return None
    try:
        return int(d[b"stt"]), int(d[b"diarize"])
    except (KeyError, ValueError):
        return None


def xoa(job_id: uuid.UUID | str) -> None:
    """Dọn khi job kết thúc — giá trị cuối đã nằm trong Postgres."""
    try:
        get_redis().delete(_khoa(job_id))
    except Exception:
        logger.warning("Không xoá được tiến độ Redis", exc_info=True)
