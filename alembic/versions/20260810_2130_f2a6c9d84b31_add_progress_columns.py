"""`audio_jobs.progress_stt` / `progress_diarize` — tiến độ % của hai việc chạy song song.

VÌ SAO HAI CỘT CHỨ KHÔNG PHẢI MỘT

STT và diarization chạy đồng thời nhưng tốc độ lệch nhau rất xa: STT trên GPU Modal đo được
~0.05x thời gian thật, còn diarization trên CPU chậm hơn nhiều lần. Gộp thành một thanh tiến
trình thì nó sẽ vọt lên gần đầy trong vài giây rồi đứng im hàng chục phút — người dùng nhìn
không phân biệt được với treo máy, đúng thứ mà thanh tiến trình sinh ra để tránh.

Hai cột riêng cho phép giao diện nói rõ: "văn bản xong rồi, đang chờ tách người nói".

Kiểu `Integer` nullable, KHÔNG default 0: NULL mang nghĩa "bước này chưa chạy / không chạy"
(vd máy thiếu model diarization thì chỉ có STT), khác hẳn với 0 nghĩa là "đã bắt đầu, chưa
xong đoạn nào". Phân biệt được hai cái đó thì giao diện mới biết khi nào nên ẩn thanh đi.

Revision ID: f2a6c9d84b31
Revises: e1f4b8d37c92
Create Date: 2026-08-10 21:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2a6c9d84b31"
down_revision: str | Sequence[str] | None = "e1f4b8d37c92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("audio_jobs") as batch:
        batch.add_column(sa.Column("progress_stt", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("progress_diarize", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("audio_jobs") as batch:
        batch.drop_column("progress_diarize")
        batch.drop_column("progress_stt")
