"""Thêm nhãn người nói vào `transcript_segments`.

Hai cột đều nullable — điền theo từng module:

- Tóm tắt MP3 (5.1): luôn NULL. File trộn sẵn 1 luồng, không tách được ai nói và
  Phase 1 KHÔNG làm speaker diarization (xem ARCHITECTURE.md §B).
- Cuộc họp của hệ thống (5.4): điền từ participant track của LiveKit — mỗi người
  1 track riêng nên biết chắc chắn, không phải đoán.

Thêm lúc bảng còn rỗng thì gần như miễn phí; thêm sau khi đã có dữ liệu và code
chạy khắp nơi thì tốn hơn nhiều.

Revision ID: b3c7e1a94f22
Revises: b2c8e4f91a03
Create Date: 2026-08-06 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3c7e1a94f22"
down_revision: str | Sequence[str] | None = "b2c8e4f91a03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # batch_alter_table: Postgres chạy ALTER thẳng, SQLite dùng copy-and-move
    # (SQLite không hỗ trợ ALTER ... ADD CONSTRAINT)
    with op.batch_alter_table("transcript_segments") as batch:
        batch.add_column(sa.Column("speaker_label", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("speaker_user_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_transcript_segments_speaker_user_id_users",
            "users",
            ["speaker_user_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("transcript_segments") as batch:
        batch.drop_constraint(
            "fk_transcript_segments_speaker_user_id_users",
            type_="foreignkey",
        )
        batch.drop_column("speaker_user_id")
        batch.drop_column("speaker_label")
