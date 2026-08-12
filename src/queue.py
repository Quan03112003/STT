"""Hàng đợi job nền bằng RQ — thay `BackgroundTasks` của FastAPI.

VÌ SAO ĐỔI (chi tiết ở `docs/architecture/11-han-che-va-huong-mo-rong.md` §1a, §5):
`BackgroundTasks` chạy ngay trong tiến trình web, nên server restart là job chết — mà chết
KHÔNG phải exception, `try/except/finally` không bắt được. Dòng DB kẹt lại ở `processing`
vĩnh viễn và không có đường cứu. RQ tách worker ra tiến trình riêng: restart web không đụng
tới job đang chạy, và job chết thì Redis biết (xem `job_status_service.py`).

CHỈ CÓ MỘT HÀNG ĐỢI (`audio`) Ở PHASE 1
STT và tóm tắt dùng chung một queue để mọi việc nặng nối đuôi nhau, không chạy song song
tranh CPU. Máy dev 8 lõi mà chạy 2 job PhoWhisper cùng lúc thì cả hai đều chậm hơn là chạy
lần lượt. Cần song song thì tăng số worker, đừng tăng số queue.
"""

from __future__ import annotations

from functools import lru_cache

from redis import Redis
from rq import Queue

from src.config import get_settings

TEN_QUEUE = "audio"


@lru_cache
def get_redis() -> Redis:
    """Kết nối Redis dùng chung. `lru_cache` để cả tiến trình xài một pool."""
    settings = get_settings()
    return Redis.from_url(settings.redis_url)


@lru_cache
def get_queue() -> Queue:
    """Hàng đợi `audio`.

    `default_timeout` lấy từ config (mặc định 2 tiếng) chứ KHÔNG để mặc định 180s của RQ —
    file 15 phút hiện mất 15-20 phút xử lý, để mặc định là RQ giết ngang mọi job dài.
    """
    settings = get_settings()
    return Queue(
        TEN_QUEUE,
        connection=get_redis(),
        default_timeout=settings.rq_job_timeout,
    )


def redis_song() -> bool:
    """Redis có kết nối được không — dùng cho `/health` và để báo lỗi sớm khi enqueue."""
    try:
        return bool(get_redis().ping())
    except Exception:
        return False
