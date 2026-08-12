"""Phương án A: `transcript_segments` nhận được cả nguồn MP3 lẫn nguồn cuộc họp.

Trước: `job_id` NOT NULL, khoá ngoại cứng vào `audio_jobs` -> cuộc họp KHÔNG có chỗ ghi
transcript, vì cuộc họp không sinh ra `audio_job` nào.

Sau: `job_id` và `meeting_id` đều nullable, ràng buộc CHECK bắt đúng MỘT trong hai có giá trị.

| Nguồn                  | job_id | meeting_id | chunk_index | speaker_label |
|------------------------|--------|------------|-------------|---------------|
| Upload MP3 (5.1)       | có     | NULL       | 0,1,2...    | NULL          |
| Cuộc họp LiveKit (5.4) | NULL   | có         | NULL        | tên người nói |

Vì sao dùng chung bảng thay vì tạo `meeting_transcript_segments` riêng: toàn bộ tầng agent
(Curator -> Analyst -> Critic) và bảng `citations` đọc `transcript_segments`. Tách bảng thì
phải nhân đôi tất cả những thứ đó.

`chunk_index` cũng chuyển sang nullable: cuộc họp realtime ghi transcript theo cửa sổ trượt,
không chia file thành chunk.

Revision ID: d7e9a3c25b18
Revises: c5d8f2b16e07
Create Date: 2026-08-07 11:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7e9a3c25b18"
down_revision: str | Sequence[str] | None = "c5d8f2b16e07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_NAME = "ck_transcript_segments_one_source"
CHECK_SQL = "(job_id IS NOT NULL) <> (meeting_id IS NOT NULL)"


def upgrade() -> None:
    # batch_alter_table để chạy được cả trên SQLite (test cục bộ) lẫn Postgres
    with op.batch_alter_table("transcript_segments") as batch:
        batch.add_column(sa.Column("meeting_id", sa.Uuid(), nullable=True))
        batch.alter_column("job_id", existing_type=sa.Uuid(), nullable=True)
        batch.alter_column("chunk_index", existing_type=sa.Integer(), nullable=True)
        batch.create_foreign_key(
            "fk_transcript_segments_meeting_id_meetings",
            "meetings",
            ["meeting_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_check_constraint(CHECK_NAME, CHECK_SQL)

    op.create_index(
        "ix_transcript_segments_meeting",
        "transcript_segments",
        ["meeting_id", "start_ms"],
    )


def downgrade() -> None:
    op.drop_index("ix_transcript_segments_meeting", table_name="transcript_segments")

    # Dữ liệu của cuộc họp không lùi được về schema cũ (job_id NOT NULL) -> phải xoá.
    op.execute("DELETE FROM transcript_segments WHERE meeting_id IS NOT NULL")

    with op.batch_alter_table("transcript_segments") as batch:
        batch.drop_constraint(CHECK_NAME, type_="check")
        batch.drop_constraint("fk_transcript_segments_meeting_id_meetings", type_="foreignkey")
        batch.drop_column("meeting_id")
        batch.alter_column("chunk_index", existing_type=sa.Integer(), nullable=False)
        batch.alter_column("job_id", existing_type=sa.Uuid(), nullable=False)
