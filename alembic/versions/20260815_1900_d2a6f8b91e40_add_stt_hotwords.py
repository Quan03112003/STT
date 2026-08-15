"""Add per-job PhoWhisper hotwords.

Revision ID: d2a6f8b91e40
Revises: c9e4f1a72b60
Create Date: 2026-08-15 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d2a6f8b91e40"
down_revision: str | Sequence[str] | None = "c9e4f1a72b60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("audio_jobs") as batch_op:
        batch_op.add_column(sa.Column("stt_hotwords", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("audio_jobs") as batch_op:
        batch_op.drop_column("stt_hotwords")
