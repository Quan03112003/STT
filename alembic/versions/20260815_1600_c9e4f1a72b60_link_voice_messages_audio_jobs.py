"""Link chat voice messages to the shared PhoWhisper audio pipeline.

Revision ID: c9e4f1a72b60
Revises: b4d7e9a18c53
Create Date: 2026-08-15 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9e4f1a72b60"
down_revision: str | Sequence[str] | None = "b4d7e9a18c53"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("messages") as batch_op:
        batch_op.add_column(sa.Column("audio_job_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_messages_audio_job_id_audio_jobs",
            "audio_jobs",
            ["audio_job_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ux_messages_audio_job_id", ["audio_job_id"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("messages") as batch_op:
        batch_op.drop_index("ux_messages_audio_job_id")
        batch_op.drop_constraint(
            "fk_messages_audio_job_id_audio_jobs",
            type_="foreignkey",
        )
        batch_op.drop_column("audio_job_id")
