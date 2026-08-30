"""Healthcheck cho container `worker` — thoát 0 nếu worker còn sống và đang nghe hàng đợi.

VÌ SAO CẦN FILE NÀY: container `worker` dùng CHUNG image với backend, nên nó thừa hưởng
`HEALTHCHECK` trong `Dockerfile` — cái gọi `http://localhost:8000/health`. Nhưng worker
không chạy web server nào, nên healthcheck đó KHÔNG BAO GIỜ xanh: `docker ps` báo
`unhealthy` vĩnh viễn dù worker vẫn nhận job bình thường.

Hại thật sự không phải cái nhãn đỏ, mà là nó vô hiệu hoá một công cụ: ai đó thêm
`depends_on: {worker: {condition: service_healthy}}` thì compose treo mãi mãi.

CÁCH KIỂM: hỏi thẳng Redis xem có worker nào ĐĂNG KÝ TỪ CHÍNH CONTAINER NÀY không.
Lọc theo `hostname` chứ không đếm tổng số worker — nếu không, một worker chết ở container
khác vẫn làm container này báo xanh, đúng kiểu healthcheck nói dối.

Thoát 1 (unhealthy) khi: không nối được Redis, hoặc không có worker nào của container này.
"""

from __future__ import annotations

import socket
import sys
from pathlib import Path

# Chạy bằng `python scripts/rq_worker_healthcheck.py` nên thư mục gốc repo KHÔNG nằm sẵn
# trong `sys.path` — thiếu dòng này là `import src.queue` báo "No module named 'src'" và
# healthcheck đỏ oan dù worker hoàn toàn khoẻ. `rq_worker.py` cũng làm đúng như vậy.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    try:
        from rq import Worker

        from src.queue import get_redis
    except Exception as exc:  # noqa: BLE001
        print(f"khong import duoc rq/redis: {exc}", file=sys.stderr)
        return 1

    ten_may = socket.gethostname()
    try:
        cua_toi = [w for w in Worker.all(connection=get_redis()) if w.hostname == ten_may]
    except Exception as exc:  # noqa: BLE001
        print(f"khong hoi duoc Redis: {exc}", file=sys.stderr)
        return 1

    if not cua_toi:
        print(f"khong co worker nao dang ky tu container {ten_may}", file=sys.stderr)
        return 1

    # `busy` cũng là khoẻ: worker đang chạy job dài (STT 15-20 phút) vẫn phải xanh.
    trang_thai = ", ".join(f"{w.name[:12]}={w.get_state()}" for w in cua_toi)
    print(f"ok: {len(cua_toi)} worker ({trang_thai})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
