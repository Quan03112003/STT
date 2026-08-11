"""audio_jobs.num_speakers — số người nói do user chọn khi bấm chuyển văn bản.

NULL = tự nhận dạng (sherpa FastClustering num_clusters=-1).
Có giá trị 1–20 = ép đúng số cluster.

Revision ID: a8c3e5f17d42
Revises: f2a6c9d84b31
Create Date: 2026-08-11 20:25:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a8c3e5f17d42"
down_revision: str | Sequence[str] | None = "f2a6c9d84b31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("audio_jobs") as batch:
        batch.add_column(sa.Column("num_speakers", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("audio_jobs") as batch:
        batch.drop_column("num_speakers")
