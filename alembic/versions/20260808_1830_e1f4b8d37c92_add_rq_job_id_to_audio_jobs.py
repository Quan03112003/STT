"""`audio_jobs.rq_job_id` — nối trạng thái trong Postgres với hàng đợi RQ trong Redis.

VÌ SAO CẦN CỘT NÀY

Chuyển từ `BackgroundTasks` sang RQ tạo ra HAI NGUỒN SỰ THẬT:

| Câu hỏi                        | Trả lời nằm ở |
|--------------------------------|---------------|
| Job này trạng thái gì?         | Postgres — `audio_jobs.status` |
| Job này còn sống hay đã chết?  | Redis — registry của RQ |

Chúng KHÔNG tự đồng bộ. Worker bị SIGKILL giữa chừng thì Redis biết, nhưng `status` trong
Postgres vẫn nằm nguyên ở `processing` — đúng con bug thời BackgroundTasks. RQ tự nó KHÔNG
chữa được chuyện đó.

Cột này là cây cầu: có `rq_job_id` thì lúc đọc job mới hỏi ngược được Redis "job kia còn
sống không?", rồi sửa `status` cho khớp (xem `services/job_status_service.py`).

NULL khi nào: job vừa upload chưa chạy lần nào, hoặc chạy bằng `scripts/process_audio_jobs.py`
(worker polling cũ, không qua Redis). Cả hai đều hợp lệ nên cột để nullable, không default.

KHÔNG đánh index: chỉ tra theo chiều `audio_jobs.id` -> `rq_job_id`, chưa bao giờ tra ngược.
Thêm index lúc này là tốn ghi mà không ai đọc.

Revision ID: e1f4b8d37c92
Revises: d7e9a3c25b18
Create Date: 2026-08-08 18:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e1f4b8d37c92"
down_revision: str | Sequence[str] | None = "d7e9a3c25b18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # batch_alter_table để chạy được cả trên SQLite (test cục bộ) lẫn Postgres
    with op.batch_alter_table("audio_jobs") as batch:
        batch.add_column(sa.Column("rq_job_id", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("audio_jobs") as batch:
        batch.drop_column("rq_job_id")
